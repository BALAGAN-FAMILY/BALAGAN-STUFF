from __future__ import annotations

import asyncio
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect


class NodeGateway:
    def __init__(self) -> None:
        self._connections: dict[str, WebSocket] = {}
        self._lock = asyncio.Lock()

    async def connect(self, node_id: str, websocket: WebSocket) -> None:
        async with self._lock:
            previous = self._connections.get(node_id)
            self._connections[node_id] = websocket
        if previous is not None and previous is not websocket:
            try:
                await previous.close(code=1012, reason="superseded by reconnect")
            except RuntimeError as exc:
                if exc.__class__.__name__ != "WebSocketDisconnected":
                    raise

    async def disconnect(self, node_id: str, websocket: WebSocket) -> bool:
        async with self._lock:
            if self._connections.get(node_id) is websocket:
                self._connections.pop(node_id, None)
                return True
        return False

    async def send(self, node_id: str, message: dict[str, Any]) -> bool:
        async with self._lock:
            websocket = self._connections.get(node_id)
        if websocket is None:
            return False
        try:
            await websocket.send_json(message)
        except WebSocketDisconnect:
            return False
        except RuntimeError as exc:
            if exc.__class__.__name__ != "WebSocketDisconnected":
                raise
            return False
        return True

    def connected_node_ids(self) -> tuple[str, ...]:
        return tuple(self._connections)

    def is_connected(self, node_id: str) -> bool:
        return node_id in self._connections
