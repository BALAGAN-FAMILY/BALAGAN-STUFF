from __future__ import annotations

import argparse
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse


class SubscriptionEdgeHandler(BaseHTTPRequestHandler):
    server_version = "balagan-subscription-edge/1.0"

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/healthz":
            self._send(200, "ok\n", {"Content-Type": "text/plain; charset=utf-8"})
            return
        prefix = "/subscription/"
        if not parsed.path.startswith(prefix):
            self._send(404, "not found\n", {"Content-Type": "text/plain; charset=utf-8"})
            return
        token = unquote(parsed.path[len(prefix) :])
        if not token or "/" in token:
            self._send(404, "not found\n", {"Content-Type": "text/plain; charset=utf-8"})
            return
        row = self.server.lookup(token)  # type: ignore[attr-defined]
        if row is None:
            self._send(404, "subscription not found\n", {"Content-Type": "text/plain; charset=utf-8"})
            return
        headers = {str(k): str(v) for k, v in row["headers"].items()}
        headers.setdefault("Content-Type", "text/plain; charset=utf-8")
        self._send(200, row["content"], headers)

    def log_message(self, format: str, *args: object) -> None:
        return

    def _send(self, status: int, body: str, headers: dict[str, str]) -> None:
        data = body.encode("utf-8")
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class SubscriptionEdgeServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], database_path: Path):
        super().__init__(address, SubscriptionEdgeHandler)
        self.database_path = database_path

    def lookup(self, token: str) -> dict[str, object] | None:
        uri = f"file:{self.database_path}?mode=ro"
        with sqlite3.connect(uri, uri=True) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                "SELECT content, headers_json FROM subscription_cache WHERE token = ?",
                (token,),
            ).fetchone()
        if row is None:
            return None
        return {"content": row["content"], "headers": json.loads(row["headers_json"])}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=2096)
    args = parser.parse_args(argv)
    server = SubscriptionEdgeServer((args.host, args.port), args.database)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        return 0
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
