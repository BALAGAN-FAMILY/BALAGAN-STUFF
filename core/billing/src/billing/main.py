import uvicorn

from .app import create_app

app = create_app()


def run() -> None:
    uvicorn.run("billing.main:app", host="127.0.0.1", port=8090)
