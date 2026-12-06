# GamePulse

> AI-assisted portfolio prototype; uses synthetic examples only.

**A game telemetry pipeline and SQL cohort explorer.** Follow first opens through day-one retention, day-seven retention and first-week purchasing. Designed to answer a common mobile analytics question: after a player opens the game, do they come back or buy anything?

![Static preview generated from the same synthetic cohort query as the dashboard](docs/dashboard.svg)

## Run it

Requires **Python 3.11+**, built-in SQLite, and a modern browser. No accounts, API keys, package installs or game data required.

```sh
python -m gamepulse demo
python -m gamepulse serve
```

Open **http://127.0.0.1:8080**. Try **AU / Android**, then look at how the newest cohorts show incomplete retention windows. The demo uses synthetic events. Re-running it with the same date is safe; use a fresh database for a different synthetic snapshot.

For a reproducible CLI sample and the test suite:

```sh
python -m gamepulse --db sample.sqlite3 demo --as-of 2026-12-09
python -m gamepulse --db sample.sqlite3 report --as-of 2026-12-09 --country AU --platform android
python -m unittest discover -s tests -v
```

That fixed fixture yields **133 first opens**, **61/131 D1**, **21/86 D7**, and **5/93 buyers** for AU/Android. With the fixed demo in the browser, set the cutoff to **2026-12-09** and the cohort dates to **2026-11-19** through **2026-12-08**. Leave country and platform blank to see all cohorts, or apply filters.

## Event API

```sh
curl --json @docs/example-events.json http://127.0.0.1:8080/api/events
curl 'http://127.0.0.1:8080/api/cohorts?start=2026-11-19&end=2026-12-08&as_of=2026-12-09&country=AU&platform=android'
```

Use `python -m gamepulse ingest docs/example-events.json` to import without HTTP. See [event contract and metric definitions](docs/architecture.md). Exact retries return duplicate counts; changed payloads under the same event ID or a reused purchase transaction ID return an HTTP `409` and roll back the whole batch.

## Design highlights

- **Replay-safe ingest:** Validate strict v1 fields, normalize timestamps to UTC, and commit batches atomically. SQLite constraints plus an immediate transaction serialize competing writers.
- **Stable first-open attribution:** Rank each player's first opens globally before filtering by cohort range, country or platform. Filtering first would accidentally count returning players as new.
- **Honest denominators:** Right-censor incomplete cohorts instead of treating players as lost; total rates use observable people, not an average of daily percentages.
- **Reviewable end to end:** Local HTTP server and vanilla JavaScript UI, example events, deterministic docs, and test/CI coverage for boundary cases.

This is a local reference system, not live game analytics. Purchase events are positive real-money purchase claims from the producer, not independently validated receipts. It does not report revenue, subscriptions, or ad attribution. The producer and deployment security boundaries are described in the [architecture notes](docs/architecture.md).
