from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from pathlib import Path

from .descriptors import DescriptorLoader, InboundDescriptor


class DescriptorWatcher:
    def __init__(
        self,
        loader: DescriptorLoader,
        directory: Path,
        interval_seconds: int,
        on_change: Callable[[list[InboundDescriptor]], Awaitable[None]],
        initial: list[InboundDescriptor] | None = None,
    ) -> None:
        self.loader = loader
        self.directory = directory
        self.interval_seconds = interval_seconds
        self.on_change = on_change
        self._fingerprint = _fingerprint(initial or [])

    async def run(self, stop_event: asyncio.Event) -> None:
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=self.interval_seconds)
            except TimeoutError:
                descriptors = self.loader.discover(self.directory)
                fingerprint = _fingerprint(descriptors)
                if fingerprint != self._fingerprint:
                    await self.on_change(descriptors)
                    self._fingerprint = fingerprint


def _fingerprint(descriptors: list[InboundDescriptor]) -> str:
    document = [asdict(descriptor) for descriptor in descriptors]
    encoded = json.dumps(document, default=str, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()
