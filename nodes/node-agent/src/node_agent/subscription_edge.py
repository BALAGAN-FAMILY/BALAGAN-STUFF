"""Loopback-only HTTP view of the durable subscription replica."""

from __future__ import annotations

import hashlib
import json
import socket
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .journal import CommandJournal


def request_admission(socket_path: Path, token: str, hwid: str) -> str:
    message = {
        "token_hash": hashlib.sha256(token.encode()).hexdigest(),
        "hwid": hwid,
    }
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(6)
            connection.connect(str(socket_path))
            connection.sendall(json.dumps(message).encode() + b"\n")
            with connection.makefile("rb") as reader:
                data = reader.readline(1024)
        decision = json.loads(data).get("decision")
        return decision if isinstance(decision, str) else "unavailable"
    except (OSError, ValueError, AttributeError):
        return "unavailable"


def make_handler(
    journal: CommandJournal,
    admission: Callable[[str, str], str] | None = None,
) -> type[BaseHTTPRequestHandler]:
    class SubscriptionHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            path = urlsplit(self.path).path
            if path in {"/health", "/healthz"}:
                self._respond(
                    200, b"ok\n", {"content-type": "text/plain; charset=utf-8"}
                )
                return
            if not path.startswith("/subscription/"):
                self._respond(404, b"not found\n", {})
                return
            token = unquote(path.removeprefix("/subscription/"))
            if not token or "/" in token or len(token) > 512:
                self._respond(404, b"not found\n", {})
                return
            hwid = self.headers.get("X-HWID")
            if not hwid or not hwid.strip() or len(hwid) > 256:
                self._respond(428, b"X-HWID required\n", {})
                return
            decision = admission(token, hwid) if admission else "unavailable"
            if decision != "allowed":
                status = {
                    "hwid_required": 428,
                    "not_found": 404,
                    "gone": 410,
                    "blocked": 423,
                    "inactive": 403,
                    "device_limit_reached": 403,
                }.get(decision, 503)
                self._respond(status, b"subscription unavailable\n", {})
                return
            replica = journal.subscription_get(token)
            if replica is None:
                status = 410 if journal.subscription_gone(token) else 404
                self._respond(status, b"not found\n", {})
                return
            content, headers = replica
            self._respond(200, content.encode("utf-8"), headers)

        def _respond(self, status: int, body: bytes, headers: dict[str, str]) -> None:
            self.send_response(status)
            self.send_header("Cache-Control", "no-store")
            for name, value in headers.items():
                if name.lower() == "cache-control":
                    continue
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            # Subscription URLs contain credentials; never log request paths.
            return

    return SubscriptionHandler


def serve(
    journal: CommandJournal,
    host: str = "127.0.0.1",
    port: int = 2096,
    admission_socket: Path | None = None,
) -> None:
    admission = lambda token, hwid: (
        request_admission(admission_socket, token, hwid)
        if admission_socket
        else "unavailable"
    )
    server = ThreadingHTTPServer((host, port), make_handler(journal, admission))
    try:
        server.serve_forever()
    finally:
        server.server_close()
