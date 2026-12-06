"""Entry point for seeding, importing, reporting and serving GamePulse."""

import argparse
from datetime import date, datetime, timezone
import json
from pathlib import Path
import sqlite3
import sys

from .events import parse_json
from .seed import seed
from .server import Server
from .store import cohorts, ingest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m gamepulse", description=__doc__)
    parser.add_argument("--db", default="gamepulse.sqlite3", help="SQLite database path")
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="seed the database with synthetic events")
    demo.add_argument("--as-of", type=date.fromisoformat)
    imports = commands.add_parser("ingest", help="ingest a JSON array of events")
    imports.add_argument("file", type=Path)
    report = commands.add_parser("report", help="produce a filtered JSON cohort report")
    report.add_argument("--start")
    report.add_argument("--end")
    report.add_argument("--as-of")
    report.add_argument("--country")
    report.add_argument("--platform", choices=("android", "ios"))
    serve = commands.add_parser("serve", help="run the local web dashboard and ingest API")
    serve.add_argument("--port", type=int, default=8080)
    args = parser.parse_args(argv)
    try:
        if args.command == "serve":
            with Server(args.db, args.port) as server:
                print(f"GamePulse at http://127.0.0.1:{server.server_port}", flush=True)
                server.serve_forever()
            return 0
        if args.command == "demo":
            cutoff = args.as_of or datetime.now(timezone.utc).date()
            result = {"as_of": str(cutoff), **seed(args.db, as_of=cutoff)}
        elif args.command == "ingest":
            with args.file.open("rb") as source:
                payload = source.read(4_000_001)
            if len(payload) > 4_000_000:
                raise ValueError("import must be no more than 4,000,000 bytes")
            result = ingest(args.db, parse_json(payload))
        else:
            result = cohorts(args.db, start=args.start, end=args.end, as_of=args.as_of,
                             country=args.country, platform=args.platform)
        print(json.dumps(result, indent=2))
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, OverflowError, sqlite3.Error) as exc:
        print(f"GamePulse: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
