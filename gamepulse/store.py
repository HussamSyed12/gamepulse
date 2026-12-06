"""Atomic ingest and reproducible, event-time cohort reporting."""

from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import re
import sqlite3
from typing import Any

from .events import Event, InvalidEvent

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY NOT NULL,
    player_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('first_open', 'session', 'purchase')),
    occurred_at TEXT NOT NULL,
    country TEXT,
    platform TEXT,
    transaction_id TEXT UNIQUE,
    canonical TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS player_kind_time ON events(player_id, kind, occurred_at);
CREATE INDEX IF NOT EXISTS kind_time ON events(kind, occurred_at);
"""
COHORT_SQL = """
WITH ranked AS (
    SELECT player_id, occurred_at, country, platform,
           ROW_NUMBER() OVER (
               PARTITION BY player_id ORDER BY occurred_at, event_id
           ) AS precedence
    FROM events
    WHERE kind = 'first_open' AND occurred_at < :cutoff
),
cohort AS (
    SELECT player_id, occurred_at, country, platform, substr(occurred_at, 1, 10) AS day
    FROM ranked
    WHERE precedence = 1
      AND occurred_at >= :start AND occurred_at < :stop
      AND (:country IS NULL OR country = :country)
      AND (:platform IS NULL OR platform = :platform)
),
flags AS (
    SELECT day,
           date(day, '+2 days') <= :as_of AS d1_eligible,
           date(day, '+8 days') <= :as_of AS d7_eligible,
           date(day, '+7 days') <= :as_of AS buyers_eligible,
           EXISTS (
               SELECT 1 FROM events AS e
               WHERE e.player_id = c.player_id AND e.kind = 'session'
                 AND e.occurred_at >= date(c.day, '+1 day') || :midnight
                 AND e.occurred_at < date(c.day, '+2 days') || :midnight
           ) AS d1,
           EXISTS (
               SELECT 1 FROM events AS e
               WHERE e.player_id = c.player_id AND e.kind = 'session'
                 AND e.occurred_at >= date(c.day, '+7 days') || :midnight
                 AND e.occurred_at < date(c.day, '+8 days') || :midnight
           ) AS d7,
           EXISTS (
               SELECT 1 FROM events AS e
               WHERE e.player_id = c.player_id AND e.kind = 'purchase'
                 AND e.occurred_at >= c.occurred_at
                 AND e.occurred_at < date(c.day, '+7 days') || :midnight
           ) AS buyer
    FROM cohort AS c
)
SELECT day, COUNT(*) AS first_opens,
       SUM(d1_eligible) AS d1_eligible, SUM(d1 AND d1_eligible) AS d1_returned,
       SUM(d7_eligible) AS d7_eligible, SUM(d7 AND d7_eligible) AS d7_returned,
       SUM(buyers_eligible) AS buyers_eligible,
       SUM(buyer AND buyers_eligible) AS buyers
FROM flags GROUP BY day ORDER BY day;
"""
MIDNIGHT = "T00:00:00.000000Z"
BATCH_LIMIT = 1000


class Conflict(ValueError):
    """A previously known identifier was reused with a different payload."""


def connect(path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=5)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        return conn
    except BaseException:
        conn.close()
        raise


def ingest(path: str | Path, records: Any) -> dict[str, int]:
    """Exactly one database transaction per validated batch; safe across retries."""
    if not isinstance(records, list) or not 1 <= len(records) <= BATCH_LIMIT:
        raise InvalidEvent(f"send a nonempty JSON array of up to {BATCH_LIMIT} events")
    events: list[Event] = []
    for i, record in enumerate(records):
        try:
            events.append(Event.parse(record))
        except InvalidEvent as exc:
            raise InvalidEvent(f"event index {i}: {exc}") from exc
    inserted = duplicates = 0
    with closing(connect(path)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        for e in events:
            row = conn.execute(
                "SELECT canonical FROM events WHERE event_id=?", (e.event_id,)
            ).fetchone()
            if row is not None:
                if row["canonical"] != e.canonical():
                    raise Conflict(f"event_id reused with changed payload: {e.event_id}")
                duplicates += 1
                continue
            if e.transaction_id is not None and conn.execute(
                "SELECT 1 FROM events WHERE transaction_id=?", (e.transaction_id,)
            ).fetchone():
                raise Conflict(f"transaction_id reused under another event_id: {e.transaction_id}")
            conn.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?)",
                         (e.event_id, e.player_id, e.kind, e.occurred_at,
                          e.country, e.platform, e.transaction_id, e.canonical()))
            inserted += 1
    return {"inserted": inserted, "duplicates": duplicates}


def _date(raw: str, field: str) -> date:
    if not isinstance(raw, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", raw):
        raise ValueError(f"{field} must be YYYY-MM-DD")
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(f"invalid {field}") from exc


def _rate(numerator: int, denominator: int) -> float | None:
    return round(100 * numerator / denominator, 2) if denominator else None


def cohorts(path: str | Path, *, start: str | None = None, end: str | None = None,
            as_of: str | None = None, country: str | None = None,
            platform: str | None = None) -> dict[str, Any]:
    cutoff = _date(as_of, "as_of") if as_of is not None else datetime.now(timezone.utc).date()
    try:
        start_day = _date(start, "start") if start is not None else cutoff - timedelta(days=30)
        end_day = _date(end, "end") if end is not None else cutoff - timedelta(days=1)
        stop_day = end_day + timedelta(days=1)
    except OverflowError as exc:
        raise ValueError("date outside supported range") from exc
    if not start_day <= end_day < cutoff or (end_day - start_day).days > 365:
        raise ValueError("use up to 366 cohort days, ending before as_of")
    if country is not None and not re.fullmatch(r"[A-Z]{2}", country):
        raise ValueError("country must be an uppercase two-letter code")
    if platform not in (None, "android", "ios"):
        raise ValueError("platform must be android or ios")
    args = {
        "start": f"{start_day}{MIDNIGHT}", "stop": f"{stop_day}{MIDNIGHT}",
        "cutoff": f"{cutoff}{MIDNIGHT}", "as_of": str(cutoff),
        "midnight": MIDNIGHT, "country": country, "platform": platform,
    }
    with closing(connect(path)) as conn:
        rows = [dict(row) for row in conn.execute(COHORT_SQL, args)]
    fields = ("first_opens", "d1_eligible", "d1_returned", "d7_eligible", "d7_returned",
              "buyers_eligible", "buyers")
    totals = {key: sum(row[key] for row in rows) for key in fields}
    for row in [*rows, totals]:
        row["d1_percent"] = _rate(row["d1_returned"], row["d1_eligible"])
        row["d7_percent"] = _rate(row["d7_returned"], row["d7_eligible"])
        row["buyers_percent"] = _rate(row["buyers"], row["buyers_eligible"])
    return {"start": str(start_day), "end": str(end_day), "as_of": str(cutoff),
            "country": country, "platform": platform, "totals": totals, "cohorts": rows}
