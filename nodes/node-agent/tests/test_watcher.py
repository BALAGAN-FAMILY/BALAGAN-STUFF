from __future__ import annotations

import asyncio
from pathlib import Path

import yaml

from node_agent.descriptors import DescriptorLoader
from node_agent.watcher import DescriptorWatcher


async def test_descriptor_watcher_reports_changes(tmp_path: Path) -> None:
    token = tmp_path / "token"
    token.write_text("synthetic", encoding="utf-8")
    document = {
        "descriptor_version": "1.0",
        "instance_id": "test-one",
        "inbound_type": "xray-vless",
        "profile": "xhttp-direct",
        "adapter": "legacy_vpn_agent_v0",
        "base_url": "http://127.0.0.1:9101",
        "token_file": str(token),
        "config_schema": "balagan://schemas/inbounds/xhttp/1.0.0",
        "capabilities": ["user.create"],
    }
    path = tmp_path / "one.yml"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    loader = DescriptorLoader()
    initial = loader.discover(tmp_path)
    changes: list[list[str]] = []
    stop = asyncio.Event()

    async def on_change(descriptors):
        changes.append([descriptor.instance_id for descriptor in descriptors])
        stop.set()

    watcher = DescriptorWatcher(loader, tmp_path, 0.01, on_change, initial)
    document["instance_id"] = "test-two"
    document["base_url"] = "http://127.0.0.1:9102"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    await asyncio.wait_for(watcher.run(stop), timeout=1)
    assert changes == [["test-two"]]


async def test_descriptor_watcher_scans_unchanged_adapters_for_health(
    tmp_path: Path,
) -> None:
    loader = DescriptorLoader()
    scans: list[list[str]] = []
    stop = asyncio.Event()

    async def on_scan(descriptors):
        scans.append([descriptor.instance_id for descriptor in descriptors])
        stop.set()

    watcher = DescriptorWatcher(loader, tmp_path, 0.01, on_scan, initial=[])
    await asyncio.wait_for(watcher.run(stop), timeout=1)
    assert scans == [[]]
