from __future__ import annotations

import argparse
import asyncio
import json
import signal
import sys
from datetime import timedelta
from pathlib import Path

from . import __version__
from .config import NodeAgentConfig
from .control import ControlClient, build_ssl_context
from .descriptors import DescriptorLoader
from .enrollment import CertificateRotationClient, EnrollmentClient, EnrollmentError
from .identity import IdentityStore
from .journal import CommandJournal
from .service import NodeAgentService
from .subscription_edge import serve
from .watcher import DescriptorWatcher


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(prog="balagan-node-agent")
    result.add_argument(
        "--config", type=Path, default=Path("/etc/balagan/node-agent/config.yml")
    )
    subcommands = result.add_subparsers(dest="command", required=True)
    subcommands.add_parser("enroll")
    subcommands.add_parser("enroll-rotation-test")
    subcommands.add_parser("renew-certificate")
    subcommands.add_parser("run")
    subcommands.add_parser("subscription-edge")
    compact = subcommands.add_parser("compact-journal")
    compact.add_argument("--retention-hours", type=int, default=24)
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    config = NodeAgentConfig.load(args.config)
    if args.command in {"enroll", "enroll-rotation-test"}:
        return asyncio.run(
            _enroll(config, rotation_test=args.command == "enroll-rotation-test")
        )
    if args.command == "renew-certificate":
        return asyncio.run(_renew_certificate(config))
    if args.command == "subscription-edge":
        journal = CommandJournal(config.database_path, read_only=True)
        try:
            serve(journal)
        finally:
            journal.close()
        return 0
    if args.command == "compact-journal":
        if args.retention_hours < 1:
            parser().error("--retention-hours must be at least 1")
        journal = CommandJournal(config.database_path)
        try:
            retired = journal.compact_retired_subscription_history(
                retention=timedelta(hours=args.retention_hours)
            )
        finally:
            journal.close()
        print(json.dumps(retired, sort_keys=True))
        return 0
    return asyncio.run(_run(config))


async def _enroll(config: NodeAgentConfig, *, rotation_test: bool = False) -> int:
    store = IdentityStore(config.private_key_path, config.certificate_path)
    client = EnrollmentClient(
        config.core_url,
        store,
        ca_path=config.ca_path if config.ca_path.exists() else None,
        rotation_test=rotation_test,
    )
    result = await client.enroll(
        config.enrollment_token_path, config.node_name, __version__
    )
    node_id_path = config.state_dir / "identity/node-id"
    node_id_path.write_text(str(result["node_id"]), encoding="utf-8")
    node_id_path.chmod(0o600)
    return 0


async def _renew_certificate(config: NodeAgentConfig) -> int:
    node_id = (
        (config.state_dir / "identity/node-id").read_text(encoding="utf-8").strip()
    )
    store = IdentityStore(config.private_key_path, config.certificate_path)
    client = CertificateRotationClient(
        config.core_url,
        store,
        ca_path=config.ca_path if config.ca_path.exists() else None,
    )
    renewed = await client.renew_if_due(
        node_id=node_id,
        requested_name=config.node_name,
        renew_before_days=config.certificate_renew_before_days,
    )
    print("renewed" if renewed else "not-due")
    return 0


async def _run(config: NodeAgentConfig) -> int:
    node_id_path = config.state_dir / "identity/node-id"
    node_id = config.node_id or node_id_path.read_text(encoding="utf-8").strip()
    descriptor_loader = DescriptorLoader()
    descriptors = descriptor_loader.discover(config.descriptors_dir)
    journal = CommandJournal(config.database_path)
    service = NodeAgentService(
        node_id, journal, descriptors, node_agent_version=__version__
    )
    ssl_context = build_ssl_context(
        config.certificate_path,
        config.private_key_path,
        config.ca_path if config.ca_path.exists() else None,
    )
    client = ControlClient(
        config.core_url,
        service,
        journal,
        ssl_context,
        heartbeat_interval_seconds=config.heartbeat_interval_seconds,
    )
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signal_name in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signal_name, stop_event.set)

    async def descriptors_changed(updated_descriptors):
        descriptors_changed = await service.refresh_descriptors(updated_descriptors)
        previous_hash = journal.get_metadata("capability_hash", "")
        report = await service.capability_report()
        capability_changed = report["payload"]["capability_hash"] != previous_hash
        if descriptors_changed or capability_changed:
            journal.enqueue_outbound(report["message_id"], report)

    watcher = DescriptorWatcher(
        descriptor_loader,
        config.descriptors_dir,
        config.descriptor_scan_interval_seconds,
        descriptors_changed,
        descriptors,
    )
    watcher_task = asyncio.create_task(watcher.run(stop_event))
    certificate_task = asyncio.create_task(
        _watch_certificate_rotation(config, node_id, stop_event)
    )
    try:
        await client.run_forever(stop_event, config.reconnect_max_seconds)
    finally:
        stop_event.set()
        watcher_task.cancel()
        certificate_task.cancel()
        await asyncio.gather(watcher_task, certificate_task, return_exceptions=True)
        journal.close()
    return 0


async def _watch_certificate_rotation(
    config: NodeAgentConfig, node_id: str, stop_event: asyncio.Event
) -> None:
    store = IdentityStore(config.private_key_path, config.certificate_path)
    client = CertificateRotationClient(
        config.core_url,
        store,
        ca_path=config.ca_path if config.ca_path.exists() else None,
    )
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(
                stop_event.wait(), timeout=config.certificate_check_interval_seconds
            )
            return
        except TimeoutError:
            pass
        try:
            renewed = await client.renew_if_due(
                node_id=node_id,
                requested_name=config.node_name,
                renew_before_days=config.certificate_renew_before_days,
            )
        except EnrollmentError as exc:
            print(f"certificate renewal check failed: {exc}", file=sys.stderr)
            continue
        if renewed:
            stop_event.set()
            return


if __name__ == "__main__":
    raise SystemExit(main())
