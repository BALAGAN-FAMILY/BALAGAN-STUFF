#!/usr/bin/env python3
"""Candidate-only isolation, invoked while Neutron denies all egress/public ingress."""

import json
import pathlib
import subprocess
import sys
from uuid import UUID


def isolate(request, root=pathlib.Path("/"), run=subprocess.check_output):
    op = str(UUID(request["operation"]))
    phase = request["phase"]
    if phase not in {"test", "test-bootstrap", "final"}:
        raise ValueError("invalid clone phase")
    directory = root / "var/lib/balagan/clone-isolation" / op / phase
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    marker = directory / "stopped.json"
    if marker.exists():
        return
    containers = run(["docker", "ps", "-aq"], text=True).split()
    for container in containers:
        run(["docker", "update", "--restart=no", container], text=True)
        run(["docker", "stop", "--time", "30", container], text=True)
    if run(["docker", "ps", "-q"], text=True).strip():
        raise RuntimeError("copied containers still running")
    for service in ("x-ui", "nginx"):
        run(["systemctl", "stop", service], text=True)
    if phase == "test-bootstrap":
        # Bootstrap uses a fresh test database; the complete source is in Glance.
        # Move WAL/SHM with it. Never edit the copied production DB in place.
        for suffix in ("", "-wal", "-shm"):
            source = root / ("etc/x-ui/x-ui.db" + suffix)
            target = directory / ("x-ui.db" + suffix)
            if source.exists():
                if target.exists():
                    raise RuntimeError("ambiguous clone database backup")
                source.rename(target)
    temporary = marker.with_suffix(".tmp")
    temporary.write_text(json.dumps({"operation": op, "phase": phase}))
    temporary.chmod(0o600)
    temporary.replace(marker)


if __name__ == "__main__":
    isolate(json.load(sys.stdin))
