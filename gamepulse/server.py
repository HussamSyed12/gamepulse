"""A localhost-only reference HTTP interface for the pipeline."""

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
from urllib.parse import parse_qs, urlsplit

from .events import InvalidEvent, parse_json
from .store import Conflict, cohorts, ingest

MAX_BODY = 1_000_000
PUBLIC_ROOT = Path(__file__).with_name("web")


class Handler(BaseHTTPRequestHandler):
    server_version = "GamePulse"
    sys_version = ""

    def _send(self, status: int, payload: bytes, kind: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(payload)

    def _json(self, status: int, data: dict) -> None:
        self._send(status, json.dumps(data, separators=(",", ":")).encode(),
                   "application/json; charset=utf-8")

    def _local(self) -> bool:
        port = self.server.server_port
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == 80:
            hosts.update({"127.0.0.1", "localhost"})
        if self.headers.get("Host") not in hosts:
            self._json(HTTPStatus.FORBIDDEN, {"error": "localhost requests only"})
            return False
        return True

    def do_GET(self) -> None:
        if not self._local():
            return
        path = urlsplit(self.path)
        static = {
            "/": ("index.html", "text/html"),
            "/dashboard.js": ("dashboard.js", "text/javascript"),
            "/style.css": ("style.css", "text/css"),
        }
        if path.path in static:
            file, kind = static[path.path]
            self._send(HTTPStatus.OK, (PUBLIC_ROOT / file).read_bytes(), f"{kind}; charset=utf-8")
        elif path.path == "/api/cohorts":
            try:
                params = parse_qs(path.query, keep_blank_values=True, max_num_fields=5)
                valid = {"start", "end", "as_of", "country", "platform"}
                if set(params) - valid or any(len(v) != 1 for v in params.values()):
                    raise ValueError("unknown or repeated query parameters")
                args = {k: v[0] for k, v in params.items() if v[0] != ""}
                self._json(HTTPStatus.OK, cohorts(self.server.db, **args))
            except ValueError as exc:
                self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except sqlite3.OperationalError:
                self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "storage unavailable"})
        else:
            self._json(HTTPStatus.NOT_FOUND, {"error": "route not found"})

    def do_POST(self) -> None:
        if not self._local():
            return
        if self.path != "/api/events":
            self._json(HTTPStatus.NOT_FOUND, {"error": "route not found"})
            return
        origin = self.headers.get("Origin")
        if origin is not None and origin != "http://" + self.headers["Host"]:
            self._json(HTTPStatus.FORBIDDEN, {"error": "cross-origin ingestion is not supported"})
            return
        if self.headers.get_content_type() != "application/json":
            self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "expected application/json"})
            return
        if self.headers.get("Transfer-Encoding") is not None:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "streamed request encoding is not supported"})
            return
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self._json(HTTPStatus.LENGTH_REQUIRED, {"error": "valid Content-Length required"})
            return
        if not 0 < length <= MAX_BODY:
            self._json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": f"body must be 1–{MAX_BODY} bytes"})
            return
        try:
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise InvalidEvent("truncated request body")
            self._json(HTTPStatus.OK, ingest(self.server.db, parse_json(raw)))
        except InvalidEvent as exc:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except Conflict as exc:
            self._json(HTTPStatus.CONFLICT, {"error": str(exc)})
        except sqlite3.OperationalError:
            self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "storage unavailable"})
        except TimeoutError:
            self._json(HTTPStatus.REQUEST_TIMEOUT, {"error": "request timed out"})

    def setup(self) -> None:
        self.request.settimeout(10)
        super().setup()


class Server(ThreadingHTTPServer):
    def __init__(self, db: str, port: int):
        self.db = db
        super().__init__(("127.0.0.1", port), Handler)
