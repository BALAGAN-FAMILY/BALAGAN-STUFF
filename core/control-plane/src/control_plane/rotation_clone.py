"""Disk-copy rotation; no connection to the old guest is required."""

from __future__ import annotations

import base64
import json

from .rotation_cloud import CloudImages
from .rotation_infra import InfrastructureError, Terraform, command


class DiskClone:
    def __init__(self, backend, operation, journal):
        self.backend, self.operation, self.journal = backend, operation, journal
        self.source = backend.source(operation)
        self.previous = backend.journal(self.source["previous_operation_id"])
        self.cloud = CloudImages()

    def close(self):
        self.cloud.close()

    def image_inputs(self):
        j = self.journal
        try:
            image = self.cloud.snapshot(j, self.source, self.previous, "test")
        finally:
            # A failed snapshot must not leave an otherwise serving source off.
            if j.data.get("test_stop_intent"):
                self.cloud.source(self.source, self.previous)
                self.cloud.power(self.source["server_id"], "ACTIVE")
                j.save(test_source_restarted=True)
        flavor = self.cloud.flavor(self.cloud.source(self.source, self.previous))
        return {
            "clone_image_id": image,
            "flavor_id": flavor["id"],
            "clone_flavor": {k: flavor[k] for k in ["name", "vcpus", "ram", "disk"]},
        }

    def remote(self, program, *, payload=None):
        j = self.journal
        encoded = base64.b64encode(program.encode()).decode()
        return command(
            [
                "ssh",
                *self.backend.ssh_options(self.source, j),
                "root@" + j.data["candidate"]["ip"],
                "python3 -c \"import base64;exec(base64.b64decode('"
                + encoded
                + "'))\"",
            ],
            cwd=j.root,
            stdin=json.dumps(payload),
            timeout=180,
            output_file=j.root / "logs" / "clone-isolation.json",
        )

    def isolate(self, phase):
        j = self.journal
        inputs = self.backend.manifest.terraform["inputs"]
        self.cloud.quarantine(j, inputs["core_ssh_ipv4"])
        self.backend.wait_for_ssh(self.operation, j)
        script = (
            self.backend.manifest.repository
            / "infra/node-rotation-worker/clone_guest.py"
        ).read_text()
        self.remote(script, payload={"operation": j.id, "phase": phase})

    def test(self):
        j = self.journal
        if not j.data.get("clone_test_isolated"):
            self.isolate("test")
            j.save(clone_test_isolated=True)
        j.once(
            "test_egress",
            lambda: self.backend.capture_test_egress(
                self.operation, j, target_host=j.data["candidate"]["ip"]
            ),
        )
        if not j.data.get("clone_test_database"):
            script = (
                self.backend.manifest.repository
                / "infra/node-rotation-worker/clone_guest.py"
            ).read_text()
            self.remote(script, payload={"operation": j.id, "phase": "test-bootstrap"})
            j.save(clone_test_database=True)
        # All copied production processes are now stopped and test DB is empty.
        self.cloud.release(j, self.backend.manifest.terraform["inputs"])

    def freeze(self):
        self.cloud.snapshot(self.journal, self.source, self.previous, "final")
        return True

    def final_disk(self):
        j = self.journal
        if j.data.get("clone_final_ready"):
            if (
                self.cloud.candidate(j).get("image", {}).get("id")
                != j.data["final_image"]
            ):
                raise InfrastructureError("CLONE_FINAL_IMAGE_CHANGED")
            return
        if not j.data.get("clone_final_rebuilt"):
            image = j.data["final_image"]
            self.cloud.image(image, j, "final", self.source["server_id"])
            self.cloud.quarantine(
                j, self.backend.manifest.terraform["inputs"]["core_ssh_ipv4"]
            )
            self.cloud.rebuild(j, image)
            # Rebuild can regenerate host keys. Only this owned candidate's key
            # may be reset, after its image, server identity and IP were verified.
            known = j.root / "known_hosts"
            if known.exists():
                command(
                    ["ssh-keygen", "-R", j.data["candidate"]["ip"], "-f", str(known)],
                    cwd=j.root,
                )
            j.save(clone_final_rebuilt=True)
        self.isolate("final")
        j.save(clone_final_ready=True)

    def release(self):
        if not self.journal.data.get("clone_final_ready"):
            raise InfrastructureError("CLONE_FINAL_DISK_NOT_READY")
        self.cloud.release(self.journal, self.backend.manifest.terraform["inputs"])

    def action(self, action):
        j = self.journal
        if action == "freeze":
            return self.freeze()
        if action == "stop_candidate":
            self.cloud.candidate(j)
            self.cloud.power(j.data["candidate"]["id"], "SHUTOFF")
        elif action == "restore_source":
            self.cloud.source(self.source, self.previous)
            self.cloud.power(self.source["server_id"], "ACTIVE")
        elif action == "drain":
            # The source stays off: it must not reconnect with the same identity.
            self.cloud.source(self.source, self.previous)
            self.cloud.power(self.source["server_id"], "SHUTOFF")
        else:
            raise InfrastructureError("CLONE_ACTION_INVALID")
        return True

    def cleanup_images(self):
        # Only call after candidate destruction or after the retirement deadline.
        self.cloud.delete_images(self.journal, self.source)

    def verify_candidate_state(self):
        candidate = self.journal.data["candidate"]
        if (
            Terraform(self.backend.manifest, self.journal).verify_state(candidate["id"])
            != candidate["id"]
        ):
            raise InfrastructureError("CLONE_CANDIDATE_STATE_MISMATCH")
        self.cloud.candidate(self.journal)


def clone_call(backend, operation, journal, method, *args):
    clone = DiskClone(backend, operation, journal)
    try:
        return getattr(clone, method)(*args)
    finally:
        clone.close()
