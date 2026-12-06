"""A deterministic synthetic dataset with censored cohorts near its end."""

from datetime import date, datetime, time, timedelta, timezone
from random import Random
from typing import Any

from .store import BATCH_LIMIT, ingest


def seed(path: str, *, as_of: date) -> dict[str, int]:
    results = {"inserted": 0, "duplicates": 0}
    rng = Random(171)
    records: list[dict[str, Any]] = []
    for age in range(20, 0, -1):
        day = as_of - timedelta(days=age)
        for i in range(13 + rng.randrange(14)):
            pseudonym = f"demo-{as_of:%Y%m%d}-{age}-{i}"
            region = rng.choices(["AU", "IN", "US"], [5, 4, 3])[0]
            platform = rng.choices(["android", "ios"], [8, 2])[0]
            opened = datetime.combine(day, time(15, rng.randrange(60)), timezone.utc)
            def add(kind: str, offset: timedelta, **details: Any) -> None:
                records.append({
                    "v": 1, "event_id": f"{pseudonym}-{kind}-{offset.days}",
                    "player_id": pseudonym, "kind": kind,
                    "occurred_at": (opened + offset).isoformat(), **details
                })
            add("first_open", timedelta(), country=region, platform=platform)
            if age > 1 and rng.random() < 0.52:
                add("session", timedelta(days=1, hours=2))
            if age > 7 and rng.random() < 0.27:
                add("session", timedelta(days=7, hours=1))
            if age > 2 and rng.random() < 0.11:
                add("purchase", timedelta(days=2), amount_minor=499,
                    currency={"AU": "AUD", "IN": "INR", "US": "USD"}[region],
                    transaction_id=f"tx-{pseudonym}")
    for i in range(0, len(records), BATCH_LIMIT):
        for key, value in ingest(path, records[i:i + BATCH_LIMIT]).items():
            results[key] += value
    return results
