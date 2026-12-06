# Architecture and metric contract

```text
  JSON event array
          |
   HTTP or CLI adapter
          |
   parse, validate, UTC normalization
          |
  SQLite append-only API
   WAL / atomic transaction / unique IDs
          |
   rank first opens -> cohort filters -> bounded outcome lookups
          |
   JSON report -> local dashboard
```

## v1 contract

Every event requires a numeric `v` equal to `1`, stable `event_id`, pseudonymous `player_id`, `kind`, and ISO 8601 `occurred_at` with an explicit timezone. IDs use ASCII letters, digits, underscores and hyphens. Keep the same event ID on a retry. Timestamps are stored as fixed-width UTC strings with microsecond precision.

| Kind | Additional fields | Producer meaning |
|---|---|---|
| `first_open` | `country`, `platform` | First-open observation. Two-letter uppercase country code, `android` or `ios`. |
| `session` | None | A session start. |
| `purchase` | `transaction_id`, `currency`, `amount_minor` | A completed positive real-money purchase; never send virtual spend. |

Currency is validated for shape, not against a registry; no conversion is performed. Identifiers are global in a single database, so production inputs from multiple stores would need scoped purchase IDs. Unknown fields, versions and duplicate JSON keys are rejected. A repeated event with the same canonical JSON is accepted without another insert. An event ID with changed data, or a transaction ID under another event ID, rejects the batch. An entire batch is at most 1,000 events; HTTP bodies are at most 1 MB.

For an SDK integration, buffer events and retry transient 503/connection failures with the same IDs and bounded backoff. Do not blindly retry 400 or 409 responses; inspect the calling producer's validation or idempotency behavior.

## Semantics

All cohort dates and observation days are **UTC calendar days, not rolling 24-hour windows**. `as_of` is exclusive midnight UTC, so an `as_of=2026-12-09` report only uses completed days through 8 December. `start` and `end` are inclusive cohort dates. The browser defaults to the last 30 complete UTC dates.

1. Select each player's earliest first-open observation before `as_of`, breaking exact ties by event ID. Apply country, platform and date filters to that event only.
2. D1 / D7 retention counts a player with at least one session on cohort date +1 / +7 respectively. Eligibility begins the following midnight, after there has been time to observe the whole day.
3. A day 0–6 buyer has at least one accepted purchase at or after its exact first-open timestamp and before midnight at the start of cohort day +7. The player is eligible once that boundary is reached. Multiple purchases still count one buyer.
4. With zero eligible players the rate is null, not zero. Totals are sum of outcomes ÷ sum eligible. Empty dates are omitted.

Example: a first open at 23:45 on 1 Nov can have a D1 session at 00:01 on 2 Nov. At the 8 Nov cutoff, day 0–6 is complete, but D7 is not. At the 9 Nov cutoff both are observable. Late event arrivals can revise historical event-time reports; `as_of` does not reconstruct what was known by ingestion time.

## Trade-offs worth discussing

- **SQLite instead of a queue and warehouse:** Low operational overhead and a single transaction boundary for this workload. WAL permits concurrent readers, though writers still serialize. The first-open rank scans matching historical records; indexed per-player lookups bound outcome work. At larger scale, incrementally maintain canonical first opens, partitions, and backfill jobs with a watermark.
- **Conflict rejection over last-write-wins:** Keeps accidental identifier reuse visible rather than mutating counts silently. A production system would need an audit/quarantine flow with a deliberate correction mechanism.
- **UTC instead of local player time:** A clear stable definition, but business-local cohorts require an explicit time-zone policy. A mobile player may also have multiple device identities unless a privacy-safe account ID is designed upstream.
- **No unverified production trust:** The server binds only to loopback, restricts local host and origin, and deliberately omits auth, TLS and deployment. Before exposing it, add authenticated producers, receipt checks, caps/quotas, audit metrics and retention/deletion policies. Avoid collecting personal data.
