"""Loopback-only HTTP view of the durable subscription replica."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

from .journal import CommandJournal


def make_handler(journal: CommandJournal) -> type[BaseHTTPRequestHandler]:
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
            replica = journal.subscription_get(token)
            if replica is None:
                status = 410 if journal.subscription_gone(token) else 404
                self._respond(status, b"not found\n", {})
                return
            content, headers = replica
            self._respond(200, content.encode("utf-8"), headers)

        def _respond(self, status: int, body: bytes, headers: dict[str, str]) -> None:
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            # Subscription URLs contain credentials; never log request paths.
            return

    return SubscriptionHandler


def serve(journal: CommandJournal, host: str = "127.0.0.1", port: int = 2096) -> None:
    server = ThreadingHTTPServer((host, port), make_handler(journal))
    try:
        server.serve_forever()
    finally:
        server.server_close()
