"""Opt-in paid Cloudcore drill. Owns two disposable VPS; never uses production as source."""

from __future__ import annotations

import argparse
import base64
import json
import time
import traceback
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

from control_plane.rotation_clone import DiskClone
from control_plane.rotation_cloud import CloudImages
from control_plane.rotation_infra import (
    InfrastructureBackend,
    InfrastructureError,
    RotationManifest,
    Terraform,
    command,
    write_private,
)
from control_plane.rotation_networks import discover_networks

FIXTURE = r"""
import hashlib,json,pathlib,sqlite3,subprocess,os
root=pathlib.Path('/var/lib/balagan/rehearsal-fixture');root.mkdir(parents=True,exist_ok=True,mode=0o700)
boot=subprocess.run(['cloud-init','status','--wait'],timeout=240,capture_output=True)
if boot.returncode not in (0,2):raise RuntimeError('cloud-init failed')
subprocess.run(['apt-get','update','-qq'],check=True,timeout=180,stdout=subprocess.DEVNULL)
subprocess.run(['apt-get','install','-y','-qq','docker.io','nginx','python3-yaml','openssl'],check=True,timeout=300,stdout=subprocess.DEVNULL)
subprocess.run(['systemctl','enable','--now','docker','nginx'],check=True,capture_output=True)
pathlib.Path('/etc/x-ui').mkdir(exist_ok=True)
with sqlite3.connect('/etc/x-ui/x-ui.db') as db:
 db.executescript("CREATE TABLE clients(id text primary key,name text,password text,enabled int); CREATE TABLE settings(key text primary key,value text); CREATE TABLE manual_data(id int,data blob);")
 db.executemany('INSERT INTO clients VALUES(?,?,?,?)', [('fixture-managed','managed','fixture-password',1),('fixture-manual','manual','fixture-manual-password',1),('fixture-disabled','disabled','fixture-disabled-password',0)])
 db.executemany('INSERT INTO settings VALUES(?,?)',[('webBasePath','/fixture-private-panel/'),('webUser','fixture-admin'),('webPassword','fixture-panel-password'),('fixture','source-original')])
 db.execute('INSERT INTO manual_data VALUES(1,?)',(os.urandom(4096),))
 db.commit();db.execute('PRAGMA journal_mode=WAL')
for directory in ['/etc/balagan/node-agent','/var/lib/balagan/node-agent/identity','/etc/letsencrypt/live/fixture','/srv/rehearsal-operator']:
 pathlib.Path(directory).mkdir(parents=True,exist_ok=True)
subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','2','-subj','/CN=rehearsal.invalid','-keyout','/etc/letsencrypt/live/fixture/privkey.pem','-out','/etc/letsencrypt/live/fixture/fullchain.pem'],check=True,capture_output=True)
pathlib.Path('/srv/rehearsal-operator/unlisted-data.bin').write_bytes(os.urandom(8192))
pathlib.Path('/etc/balagan/node-agent/config.yml').write_text('node_name: fixture-only\ncore_url: https://invalid.example\n')
with sqlite3.connect('/var/lib/balagan/node-agent/journal.sqlite3') as db:
 db.execute('CREATE TABLE inbox(command_id text primary key,status text)');db.execute("INSERT INTO inbox VALUES('fixture-command','succeeded')")
pathlib.Path('/etc/systemd/system/x-ui.service').write_text('[Unit]\nDescription=Disposable clone data writer\n[Service]\nExecStart=/usr/bin/python3 -c "import sqlite3,time; d=sqlite3.connect(\'/etc/x-ui/x-ui.db\'); d.execute(\'PRAGMA journal_mode=WAL\'); time.sleep(86400)"\n[Install]\nWantedBy=multi-user.target\n')
subprocess.run(['systemctl','daemon-reload'],check=True)
subprocess.run(['systemctl','enable','--now','x-ui'],check=True,capture_output=True)
subprocess.run(['docker','run','-d','--name','rehearsal-node-agent','--restart=unless-stopped','busybox:1.37','sh','-c','while true; do sleep 10; done'],check=True,capture_output=True,timeout=180)
print('fixture_ready')
"""


READBACK = r"""
import hashlib,json,pathlib,sqlite3
with sqlite3.connect('file:/etc/x-ui/x-ui.db?mode=ro',uri=True) as d:
 clients=d.execute('select * from clients order by id').fetchall()
 settings=d.execute('select * from settings order by key').fetchall()
 blob=d.execute('select data from manual_data').fetchone()[0]
 integrity=d.execute('pragma integrity_check').fetchone()[0]
files={p:hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest() for p in ['/etc/letsencrypt/live/fixture/privkey.pem','/etc/letsencrypt/live/fixture/fullchain.pem','/srv/rehearsal-operator/unlisted-data.bin','/etc/balagan/node-agent/config.yml']}
with sqlite3.connect('file:/var/lib/balagan/node-agent/journal.sqlite3?mode=ro',uri=True) as d:inbox=d.execute('select * from inbox order by command_id').fetchall()
print(json.dumps({'clients':clients,'settings':settings,'blob_sha256':hashlib.sha256(blob).hexdigest(),'integrity':integrity,'files':files,'inbox':inbox}))
"""


def note(stage, **values):
    print(json.dumps({"stage": stage, **values}), flush=True)


def remote(backend, journal, ip, program, *, timeout=600):
    encoded = base64.b64encode(program.encode()).decode()
    return command(
        [
            "ssh",
            *backend.ssh_options({}, journal),
            "root@" + ip,
            "python3 -c \"import base64;exec(base64.b64decode('" + encoded + "'))\"",
        ],
        cwd=journal.root,
        timeout=timeout,
        output_file=journal.root / "logs/fixture-command.json",
    )


def wait_ssh(backend, journal, ip):
    deadline = time.monotonic() + 360
    while True:
        try:
            remote(backend, journal, ip, "print('ready')", timeout=25)
            return
        except InfrastructureError:
            if time.monotonic() > deadline:
                raise
            time.sleep(3)


def run(manifest_path, state_root, protected_server, source_flavor, network):
    UUID(protected_server)
    if state_root.exists() and any(state_root.iterdir()):
        raise RuntimeError(
            "A new drill requires an empty state root; retain previous failures for exact cleanup"
        )
    state_root.mkdir(parents=True, mode=0o700, exist_ok=True)
    base = RotationManifest.load(manifest_path)
    manifest = replace(
        base, repository=Path(__file__).resolve().parents[2], state_root=state_root
    )
    cloud = CloudImages()
    backend = InfrastructureBackend(manifest)
    first, clone_id = uuid4(), uuid4()
    previous, journal = backend.journal(first), backend.journal(clone_id)
    source = candidate = None
    result = {
        "protected_server": protected_server,
        "source_operation": str(first),
        "clone_operation": str(clone_id),
    }
    write_private(state_root / "drill.json", result)
    original = cloud.server(protected_server)
    protected_before = {
        k: original.get(k)
        for k in ["id", "status", "OS-EXT-STS:task_state", "image", "flavor"]
    }
    try:
        networks = discover_networks()
        selected = next(v for v in networks.values() if v["network_name"] == network)
        flavor = cloud.request(
            "compute", "GET", "/flavors/" + str(UUID(source_flavor))
        )["flavor"]
        source_inputs = {
            **base.terraform["inputs"],
            **{
                k: selected[k]
                for k in ["network_id", "network_name", "subnet_id", "subnet_cidr"]
            },
            "attempt_id": str(first),
            "clone_image_id": base.terraform["inputs"]["image_id"],
            "flavor_id": flavor["id"],
            "clone_flavor": {k: flavor[k] for k in ["name", "vcpus", "ram", "disk"]},
            "ssh_allowed_cidrs": [base.terraform["inputs"]["core_ssh_ipv4"] + "/32"],
        }
        note("create_disposable_source", network=network, flavor=flavor["name"])
        source = Terraform(manifest, previous).provision(source_inputs)
        assert source["id"] != protected_server
        previous.save(candidate=source)
        note("source_created", **source)
        source_spec = {
            "node_id": 2147483000,
            "ssh_host": source["ip"],
            "public_ip": source["ip"],
            "server_id": source["id"],
            "previous_operation_id": str(first),
            "provider": "cloudcore",
            "retirement_mode": "managed",
            "disk_clone": True,
            "node_container": "rehearsal-node-agent",
            "candidate_node_container": "rehearsal-node-agent",
            "enabled_instance_ids": ["fixture"],
        }
        # Release only the fresh, owned source after the baseline Ubuntu boot.
        cloud.release(previous, source_inputs)
        wait_ssh(backend, previous, source["ip"])
        remote(backend, previous, source["ip"], FIXTURE)
        before = json.loads(remote(backend, previous, source["ip"], READBACK))
        assert before["integrity"] == "ok"
        note("source_seeded", clients=len(before["clients"]))
        journal.save(source=source_spec)
        operation = SimpleNamespace(
            id=clone_id, source_name="fixture", target_node_id=2147483000
        )
        test_manifest = replace(manifest, sources={"fixture": source_spec})
        backend = InfrastructureBackend(test_manifest)
        disk = DiskClone(backend, operation, journal)
        try:
            note("snapshot_test")
            clone_inputs = {
                **source_inputs,
                **disk.image_inputs(),
                "attempt_id": str(clone_id),
            }
            # cloud.snapshot restart receipt must reflect the old guest is serving again.
            assert cloud.server(source["id"])["status"] == "ACTIVE"
            note("snapshot_test_ready", image=journal.data["test_image"])
            candidate = Terraform(test_manifest, journal).provision(clone_inputs)
            assert candidate["id"] not in {source["id"], protected_server}
            journal.save(candidate=candidate)
            disk.verify_candidate_state()
            note("clone_created", **candidate)
            wait_ssh(backend, journal, candidate["ip"])
            copied = json.loads(remote(backend, journal, candidate["ip"], READBACK))
            assert copied == before, "Full root disk data changed in initial clone"
            network_check = (
                "import socket;\ns=socket.socket();s.settimeout(3)\ntry:\n s.connect(("
                + repr(source_inputs["core_ssh_ipv4"])
                + ",443));print('OPEN')\nexcept OSError:print('BLOCKED')\nfinally:s.close()"
            )
            assert (
                remote(backend, journal, candidate["ip"], network_check).strip()
                == "BLOCKED"
            )
            disk.isolate("test")
            state = json.loads(
                remote(
                    backend,
                    journal,
                    candidate["ip"],
                    "import subprocess,json;d=json.loads(subprocess.check_output(['docker','inspect','rehearsal-node-agent']))[0];print(json.dumps({'running':d['State']['Running'],'restart':d['HostConfig']['RestartPolicy']['Name']}))",
                )
            )
            assert state == {"running": False, "restart": "no"}
            note(
                "initial_clone_verified",
                data_equal=True,
                egress_blocked=True,
                copied_agent_stopped=True,
            )
            # Changes made after the first snapshot must be present after final rebuild.
            mutation = "import sqlite3,pathlib;\nwith sqlite3.connect('/etc/x-ui/x-ui.db') as d:\n d.execute(\"INSERT INTO clients VALUES('fixture-after-test','new-client','new-password',1)\");d.execute(\"UPDATE settings SET value='source-final' WHERE key='fixture'\")\npathlib.Path('/srv/rehearsal-operator/after-test.txt').write_text('late operator edit')"
            remote(backend, previous, source["ip"], mutation)
            final_expected = json.loads(
                remote(backend, previous, source["ip"], READBACK)
            )
            note("snapshot_final")
            disk.freeze()
            assert cloud.server(source["id"])["status"] == "SHUTOFF"
            original_ip = candidate["ip"]
            original_id = candidate["id"]
            disk.final_disk()
            final_actual = json.loads(
                remote(backend, journal, candidate["ip"], READBACK)
            )
            assert final_actual == final_expected
            assert (
                remote(
                    backend,
                    journal,
                    candidate["ip"],
                    "import pathlib;print(pathlib.Path('/srv/rehearsal-operator/after-test.txt').read_text())",
                ).strip()
                == "late operator edit"
            )
            fresh = cloud.candidate(journal)
            assert fresh["id"] == original_id and candidate["ip"] == original_ip
            assert fresh["flavor"]["id"] == flavor["id"]
            disk.final_disk()  # Durable re-entry must not replay rebuild or restore stale disk.
            disk.release()
            assert (
                remote(backend, journal, candidate["ip"], network_check).strip()
                == "OPEN"
            )
            note(
                "final_rebuild_verified",
                clients=len(final_actual["clients"]),
                same_server=True,
                same_ip=True,
                source_stopped=True,
            )
            # Exercise failure/rollback ordering without changing any production identity.
            disk.action("stop_candidate")
            disk.action("restore_source")
            assert cloud.server(candidate["id"])["status"] == "SHUTOFF"
            assert cloud.server(source["id"])["status"] == "ACTIVE"
            wait_ssh(backend, previous, source["ip"])
            assert (
                json.loads(remote(backend, previous, source["ip"], READBACK))
                == final_expected
            )
            note("rollback_verified", candidate_stopped=True, source_restored=True)
            result["passed"] = True
        finally:
            disk.close()
    except Exception as e:
        result["passed"] = False
        result["error"] = getattr(e, "code", type(e).__name__)
        note("failed", code=result["error"])
        diagnostic = state_root / "failure.txt"
        diagnostic.write_text(traceback.format_exc())
        diagnostic.chmod(0o600)
        raise
    finally:
        write_private(state_root / "drill.json", result)
        cleanup_errors = []
        for j, c in [(journal, candidate), (previous, source)]:
            try:
                expected = c["id"] if c else None
                if expected == protected_server:
                    raise RuntimeError("protected server guard")
                Terraform(manifest, j).destroy(expected)
            except Exception as e:  # noqa: BLE001 - attempt cleanup of both owned VMs
                cleanup_errors.append(getattr(e, "code", type(e).__name__))
        if source:
            try:
                cloud.delete_images(journal, source_spec)
            except Exception as e:  # noqa: BLE001 - retain cleanup diagnostics
                cleanup_errors.append(getattr(e, "code", type(e).__name__))
        protected_after = cloud.server(protected_server)
        assert {
            k: protected_after.get(k) for k in protected_before
        } == protected_before, "Production server changed during drill"
        result.update(cleanup_errors=cleanup_errors, cleaned=not cleanup_errors)
        write_private(state_root / "drill.json", result)
        note("cleanup", errors=cleanup_errors, production_unchanged=True)
        cloud.close()
        if cleanup_errors:
            raise RuntimeError(
                "Disposable resources retained; inspect private drill journal"
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--state-root", type=Path, required=True)
    parser.add_argument("--protected-server", required=True)
    parser.add_argument("--source-flavor", required=True)
    parser.add_argument("--network", default="Internet-01")
    args = parser.parse_args()
    run(
        args.manifest,
        args.state_root,
        args.protected_server,
        args.source_flavor,
        args.network,
    )
