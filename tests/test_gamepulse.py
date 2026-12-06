from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date
import http.client
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

from gamepulse.events import Event, InvalidEvent, parse_json
from gamepulse.seed import seed
from gamepulse.server import Server
from gamepulse.store import Conflict, cohorts, ingest


def event(event_id, player, kind, occurred, **attributes):
    return {"event_id": event_id, "player_id": player, "kind": kind,
            "v": 1, "occurred_at": occurred, **attributes}


def opened(event_id, player, occurred, country="AU", platform="android"):
    return event(event_id, player, "first_open", occurred, country=country, platform=platform)


def purchase(event_id, player, occurred, transaction_id, **changes):
    return event(event_id, player, "purchase", occurred, **{
        "currency": "AUD", "amount_minor": 499, "transaction_id": transaction_id, **changes
    })


@contextmanager
def live_server(db):
    with Server(db, 0) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join(timeout=5)


def request(port, method, path, *, data=None, headers=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        connection.request(method, path, body=data, headers={} if headers is None else headers)
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read()
    finally:
        connection.close()


class GamePulseTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.db = str(Path(temporary.name) / "cohorts.sqlite3")

    def test_timestamp_normalization_and_conflict_are_distinct(self):
        first = opened("e", "a", "2026-01-01T23:15:00+11:00")
        replay = opened("e", "a", "2026-01-01T12:15:00Z")
        self.assertEqual(Event.parse(first).occurred_at, "2026-01-01T12:15:00.000000Z")
        self.assertEqual(ingest(self.db, [first]), {"inserted": 1, "duplicates": 0})
        self.assertEqual(ingest(self.db, [replay]), {"inserted": 0, "duplicates": 1})
        with self.assertRaises(Conflict):
            ingest(self.db, [dict(replay, platform="ios")])

    def test_batch_conflict_rolls_back_prior_write(self):
        older = opened("e", "a", "2026-01-01T01:00:00Z")
        ingest(self.db, [older])
        other = opened("new", "b", "2026-01-01T01:00:00Z")
        with self.assertRaises(Conflict):
            ingest(self.db, [other, dict(older, country="US")])
        self.assertEqual(ingest(self.db, [other]), {"inserted": 1, "duplicates": 0})

    def test_invalid_batch_leaves_no_partial_write(self):
        first = opened("e", "a", "2026-01-01T01:00:00Z")
        bad = purchase("buy", "a", "2026-01-02T01:00:00Z", "t", amount_minor=0)
        with self.assertRaisesRegex(InvalidEvent, "event index 1"):
            ingest(self.db, [first, bad])
        self.assertEqual(ingest(self.db, [first])["inserted"], 1)

    def test_conflicting_transaction_is_not_counted_as_another_buyer(self):
        item = purchase("one", "a", "2026-01-02T01:00:00Z", "tx")
        ingest(self.db, [item])
        with self.assertRaises(Conflict):
            ingest(self.db, [dict(item, event_id="another", player_id="b")])
        self.assertEqual(ingest(self.db, [item])["duplicates"], 1)

    def test_concurrent_retries_insert_once(self):
        items = [opened("e", "a", "2026-01-01T01:00:00Z")]
        cohorts(self.db)  # Initialize SQLite and WAL mode before accepting requests.
        with ThreadPoolExecutor(max_workers=8) as workers:
            results = list(workers.map(lambda _: ingest(self.db, items), range(20)))
        self.assertEqual(sum(result["inserted"] for result in results), 1)
        self.assertEqual(sum(result["duplicates"] for result in results), 19)

    def test_strict_json_and_schema(self):
        for raw in ['{"k": 1, "k": 2}', '{"v":NaN}', '{"v":', b'\xff']:
            with self.subTest(raw=raw), self.assertRaises(InvalidEvent):
                parse_json(raw)
        valid = opened("o", "x", "2026-01-01T01:00:00Z")
        for mutation in [
            {"v": True}, {"v": 2}, {"platform": "web"}, {"country": "Aus"},
            {"extra": "no"}, {"kind": []}, {"player_id": "bad id"},
            {"occurred_at": "2026-01-01"}, {"occurred_at": "2026-99-01T01:00:00Z"}
        ]:
            with self.subTest(mutation=mutation), self.assertRaises(InvalidEvent):
                Event.parse(valid | mutation)

    def test_filtered_cohort_uses_global_first_open_not_first_matching_open(self):
        ingest(self.db, [
            opened("late", "traveller", "2026-01-02T00:00:00Z", country="AU"),
            opened("early", "traveller", "2025-12-31T23:00:00Z", country="IN"),
            opened("real", "real", "2026-01-02T00:00:00Z", country="AU"),
            opened("ios", "ios", "2026-01-02T00:00:00Z", country="AU", platform="ios"),
        ])
        report = cohorts(self.db, country="AU", platform="android", start="2026-01-01",
                         end="2026-01-07", as_of="2026-01-08")
        self.assertEqual(report["totals"]["first_opens"], 1)

    def test_censoring_and_exact_boundary_semantics(self):
        ingest(self.db, [
            opened("openA", "a", "2026-01-01T23:45:00Z"),
            opened("openB", "b", "2026-01-01T23:45:00Z"),
            opened("openC", "c", "2026-01-08T23:45:00Z"),
            opened("future", "future", "2026-01-09T00:00:00Z"),
            event("a-d0", "a", "session", "2026-01-01T23:59:59Z"),
            event("a-d1", "a", "session", "2026-01-02T00:00:00Z"),
            event("a-d7", "a", "session", "2026-01-08T23:59:59.999999Z"),
            event("b-d2", "b", "session", "2026-01-03T00:00:00Z"),
            event("b-d8", "b", "session", "2026-01-09T00:00:00Z"),
            event("c-future", "c", "session", "2026-01-09T00:00:00Z"),
            purchase("buy1", "a", "2026-01-01T23:45:00Z", "tx-1"),
            purchase("buy2", "a", "2026-01-07T23:59:59.999999Z", "tx-2"),
            purchase("too-late", "b", "2026-01-08T00:00:00Z", "tx-3"),
            purchase("before-open", "b", "2026-01-01T23:44:59.999999Z", "tx-4"),
        ])
        cut = cohorts(self.db, as_of="2026-01-08")["cohorts"][0]
        self.assertEqual(cut["d7_eligible"], 0)
        self.assertIsNone(cut["d7_percent"])
        self.assertEqual(cut["buyers"], 1)
        full = cohorts(self.db, as_of="2026-01-09")
        self.assertEqual(full["totals"], {"first_opens": 3, "d1_eligible": 2, "d1_returned": 1,
            "d7_eligible": 2, "d7_returned": 1, "buyers_eligible": 2, "buyers": 1,
            "d1_percent": 50.0, "d7_percent": 50.0, "buyers_percent": 50.0})
        self.assertIsNone(full["cohorts"][1]["d1_percent"])

    def test_reseed_is_idempotent(self):
        first = seed(self.db, as_of=date(2026, 12, 9))
        retry = seed(self.db, as_of=date(2026, 12, 9))
        self.assertGreater(first["inserted"], 500)
        self.assertEqual(retry, {"inserted": 0, "duplicates": first["inserted"]})

    def test_integration_http_and_static_dashboard(self):
        with live_server(self.db) as port:
            status, headers, body = request(port, "GET", "/")
            self.assertEqual(status, 200)
            self.assertIn(b"Daily first-open cohorts", body)
            self.assertIn("Content-Security-Policy", headers)
            self.assertEqual(request(port, "GET", "/dashboard.js")[0], 200)
            self.assertEqual(request(port, "GET", "/private")[0], 404)
            self.assertEqual(request(port, "GET", "/api/cohorts?country=AU&country=IN")[0], 400)
            self.assertEqual(request(port, "GET", "/api/cohorts?as_of=0001-01-01")[0], 400)
            payload = json.dumps([opened("open", "a", "2026-01-01T23:45:00Z")])
            content = {"Content-Type": "application/json"}
            self.assertEqual(request(port, "POST", "/api/events", data=payload)[0], 415)
            self.assertEqual(request(port, "POST", "/api/events", data=payload,
                                     headers=content | {"Origin": "https://example.com"})[0], 403)
            self.assertEqual(request(port, "GET", "/", headers={"Host": "example.com"})[0], 403)
            for expected in [{"inserted": 1, "duplicates": 0}, {"inserted": 0, "duplicates": 1}]:
                status, _, response = request(port, "POST", "/api/events", data=payload, headers=content)
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(response), expected)
            request_path = "/api/cohorts?as_of=2026-01-10&country=AU&platform=android"
            status, _, result = request(port, "GET", request_path)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(result)["totals"]["first_opens"], 1)

    def test_cli_entrypoints(self):
        cmd = [sys.executable, "-m", "gamepulse", "--db", self.db]
        seeded = subprocess.run(cmd + ["demo", "--as-of", "2026-12-09"],
                                check=True, capture_output=True, text=True)
        self.assertGreater(json.loads(seeded.stdout)["inserted"], 0)
        result = subprocess.run(cmd + ["report", "--as-of", "2026-12-09", "--country", "AU"],
                                check=True, capture_output=True, text=True)
        self.assertGreater(json.loads(result.stdout)["totals"]["first_opens"], 0)


if __name__ == "__main__":
    unittest.main()
