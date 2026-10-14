from __future__ import annotations

import uvicorn

from .app import create_app

app = create_app()


def run() -> None:
    uvicorn.run("control_plane.main:app", host="127.0.0.1", port=8080, access_log=False)


if __name__ == "__main__":
    run()
