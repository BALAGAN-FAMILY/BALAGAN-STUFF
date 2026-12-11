from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from control_plane.rotation_clone import DiskClone
from control_plane.rotation_cloud import CloudImages
from control_plane.rotation_infra import InfrastructureError, Journal


@pytest.fixture
def cloud(tmp_path):
    j = Journal(tmp_path, str(uuid4()))
    previous = Journal(tmp_path, str(uuid4()))
    sid, cid, iid, sgid = [str(uuid4()) for _ in range(4)]
    previous.save(candidate={"id": sid, "ip": "198.51.100.8"})
    j.save(candidate={"id": cid, "ip": "198.51.100.9"})
    source = {"server_id": sid, "provider": "cloudcore", "public_ip": "198.51.100.8"}
    j.save(source=source)
    fid = str(uuid4())
    nid, subnet_id = str(uuid4()), str(uuid4())
    servers = {
        s: {
            "id": s,
            "tenant_id": "project",
            "status": "ACTIVE",
            "OS-EXT-STS:task_state": None,
            "image": {"id": "original"},
            "flavor": {"id": fid},
            "os-extended-volumes:volumes_attached": [],
            "addresses": {"public": [{"addr": ip}]},
            "metadata": {"rotation_attempt_id": owner},
        }
        for s, ip, owner in [
            (sid, source["public_ip"], previous.id),
            (cid, "198.51.100.9", j.id),
        ]
    }
    images, calls = {}, []
    rules = [
        {
            "id": "ssh",
            "direction": "ingress",
            "ethertype": "IPv4",
            "protocol": "tcp",
            "port_range_min": 22,
            "port_range_max": 22,
            "remote_ip_prefix": "198.51.100.7/32",
        }
    ]
    sg = {
        "id": sgid,
        "name": "neth1-" + j.id + "-sg",
        "project_id": "project",
        "security_group_rules": rules,
    }

    def handler(r):
        path = r.url.path
        body = json.loads(r.content) if r.content else None
        calls.append((r.method, path, body))
        if path.startswith("/flavors/"):
            return httpx.Response(
                200,
                json={
                    "flavor": {
                        "id": fid,
                        "name": "source-flavor",
                        "vcpus": 2,
                        "ram": 4096,
                        "disk": 40,
                        "swap": "",
                        "OS-FLV-EXT-DATA:ephemeral": 0,
                    }
                },
            )
        if path.startswith("/subnets/"):
            return httpx.Response(
                200,
                json={
                    "subnet": {
                        "network_id": nid,
                        "ip_version": 4,
                        "cidr": "198.51.100.0/24",
                    }
                },
            )
        if path.endswith("/action"):
            s = servers[path.split("/")[-2]]
            if "os-stop" in body:
                s["status"] = "SHUTOFF"
            elif "os-start" in body:
                s["status"] = "ACTIVE"
            elif "createImage" in body:
                value = body["createImage"]
                images[iid] = {
                    "id": iid,
                    "name": value["name"],
                    "owner": "project",
                    "visibility": "private",
                    "status": "active",
                    **value["metadata"],
                }
            elif "rebuild" in body:
                s["image"] = {"id": body["rebuild"]["imageRef"]}
                s["status"] = "ACTIVE"
            return httpx.Response(202)
        if "/servers/" in path:
            return httpx.Response(200, json={"server": servers[path.split("/")[-1]]})
        if path == "/images":
            return httpx.Response(200, json={"images": list(images.values())})
        if path.startswith("/images/"):
            value = images.get(path.split("/")[-1])
            if value is None:
                return httpx.Response(404)
            if r.method == "DELETE":
                del images[value["id"]]
                return httpx.Response(204)
            return httpx.Response(200, json=value)
        if path == "/ports":
            return httpx.Response(
                200,
                json={
                    "ports": [
                        {
                            "project_id": "project",
                            "network_id": nid,
                            "fixed_ips": [
                                {
                                    "ip_address": servers[
                                        str(r.url.params["device_id"])
                                    ]["addresses"]["public"][0]["addr"],
                                    "subnet_id": subnet_id,
                                }
                            ],
                            "port_security_enabled": True,
                            "security_groups": [sgid],
                        }
                    ]
                },
            )
        if path.startswith("/security-groups/"):
            return httpx.Response(200, json={"security_group": sg})
        if path.startswith("/security-group-rules/"):
            rules[:] = [x for x in rules if x["id"] != path.split("/")[-1]]
            return httpx.Response(204)
        if path == "/security-group-rules":
            rules.append({"id": str(uuid4()), **body["security_group_rule"]})
            return httpx.Response(201, json={})
        raise AssertionError(path)

    api = CloudImages(httpx.Client(transport=httpx.MockTransport(handler)))
    api.headers = {"X-Auth-Token": "synthetic"}
    api.project = "project"
    api.endpoints = {
        s: "https://cloud.invalid" for s in ["compute", "image", "network"]
    }
    return SimpleNamespace(
        api=api,
        journal=j,
        previous=previous,
        source=source,
        servers=servers,
        images=images,
        rules=rules,
        calls=calls,
        sg=sg,
        image_id=iid,
    )


def test_snapshot_requires_stopped_source_and_resumes_without_duplicate(cloud):
    c = cloud
    identifier = c.api.snapshot(c.journal, c.source, c.previous, "test")
    assert identifier == c.image_id
    assert c.servers[c.source["server_id"]]["status"] == "SHUTOFF"
    assert c.journal.data["test_stop_intent"]
    c.api.snapshot(c.journal, c.source, c.previous, "test")
    assert sum("createImage" in (body or {}) for _, _, body in c.calls) == 1


@pytest.mark.parametrize(
    "field,value,code",
    [
        ("tenant_id", "foreign", "OWNER_MISMATCH"),
        ("os-extended-volumes:volumes_attached", [{"id": "volume"}], "LOCAL_ROOT_ONLY"),
        ("image", {}, "LOCAL_ROOT_ONLY"),
        ("metadata", {"rotation_attempt_id": "foreign"}, "LOCAL_ROOT_ONLY"),
        ("addresses", {}, "ADDRESS_MISMATCH"),
    ],
)
def test_invalid_source_is_never_stopped(cloud, field, value, code):
    c = cloud
    c.servers[c.source["server_id"]][field] = value
    with pytest.raises(InfrastructureError, match=code):
        c.api.snapshot(c.journal, c.source, c.previous, "test")
    assert not any(method == "POST" for method, _, _ in c.calls)


def test_quarantine_removes_ipv6_egress_and_public_ingress(cloud):
    c = cloud
    c.rules.extend(
        [
            {"id": "v6", "direction": "egress", "ethertype": "IPv6"},
            {"id": "vpn", "direction": "ingress", "port_range_min": 443},
        ]
    )
    c.api.quarantine(c.journal, "198.51.100.7")
    assert len(c.rules) == 4
    assert all(
        r.get("protocol") == "udp" and r.get("port_range_min") in (67, 68)
        for r in c.rules
        if r["id"] != "ssh"
    )
    c.api.release(c.journal, {})
    count = len(c.rules)
    c.api.release(c.journal, {})
    assert len(c.rules) == count == 8
    c.api.quarantine(c.journal, "198.51.100.7")
    assert len(c.rules) == 4


def test_wrong_candidate_is_not_quarantined_or_rebuilt(cloud):
    c = cloud
    c.servers[c.journal.data["candidate"]["id"]]["metadata"] = {}
    with pytest.raises(InfrastructureError, match="CANDIDATE_OWNER"):
        c.api.quarantine(c.journal, "198.51.100.7")
    assert not any(method in {"POST", "DELETE"} for method, _, _ in c.calls)


def test_stateless_security_group_is_rejected_before_mutation(cloud):
    c = cloud
    c.sg["stateful"] = False
    with pytest.raises(InfrastructureError, match="STATEFUL_SECURITY_GROUP_REQUIRED"):
        c.api.quarantine(c.journal, "198.51.100.7")
    assert not any(method in {"POST", "DELETE"} for method, _, _ in c.calls)


def test_rebuild_same_server_once_and_recover_reply_loss(cloud):
    c = cloud
    c.api.snapshot(c.journal, c.source, c.previous, "final")
    c.api.rebuild(c.journal, c.image_id)
    c.api.rebuild(c.journal, c.image_id)
    assert sum("rebuild" in (body or {}) for _, _, body in c.calls) == 1
    assert c.servers[c.journal.data["candidate"]["id"]]["image"]["id"] == c.image_id


def test_snapshot_adopts_image_after_lost_create_reply(cloud):
    c = cloud
    identifier = c.api.snapshot(c.journal, c.source, c.previous, "test")
    # The create intent survived, the successful image checkpoint did not.
    data = dict(c.journal.data)
    del data["test_image"]
    c.journal.path.write_text(json.dumps(data))
    reopened = Journal(c.journal.root.parent, c.journal.id)
    assert c.api.snapshot(reopened, c.source, c.previous, "test") == identifier
    assert sum("createImage" in (body or {}) for _, _, body in c.calls) == 1


def test_foreign_image_is_retained_even_during_cleanup(cloud):
    c = cloud
    identifier = c.api.snapshot(c.journal, c.source, c.previous, "test")
    c.images[identifier]["owner"] = "foreign"
    with pytest.raises(InfrastructureError, match="IMAGE_OWNER"):
        c.api.delete_images(c.journal, c.source)
    assert identifier in c.images


def test_image_cleanup_repeated_is_safe(cloud):
    c = cloud
    c.api.snapshot(c.journal, c.source, c.previous, "test")
    c.api.delete_images(c.journal, c.source)
    c.api.delete_images(c.journal, c.source)
    assert not c.images


def test_initial_snapshot_failure_still_restarts_source(cloud):
    c = cloud
    clone = DiskClone.__new__(DiskClone)
    clone.journal, clone.source, clone.previous, clone.cloud = (
        c.journal,
        c.source,
        c.previous,
        c.api,
    )
    c.servers[c.source["server_id"]]["status"] = "SHUTOFF"
    c.journal.save(test_stop_intent=True)

    def fail(*args):
        raise InfrastructureError("CLONE_SNAPSHOT_FAILED")

    c.api.snapshot = fail
    with pytest.raises(InfrastructureError, match="SNAPSHOT_FAILED"):
        clone.image_inputs()
    assert c.servers[c.source["server_id"]]["status"] == "ACTIVE"
    assert c.journal.data["test_source_restarted"]


def test_guest_stops_copied_containers_and_moves_test_db_only(tmp_path):
    # tests -> control-plane -> core -> repository
    script = (
        Path(__file__).resolve().parents[3]
        / "infra/node-rotation-worker/clone_guest.py"
    )
    spec = importlib.util.spec_from_file_location("clone_guest_test", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    calls = []

    def run(args, **kwargs):
        calls.append(args)
        return "one\ntwo\n" if args == ["docker", "ps", "-aq"] else ""

    db = tmp_path / "etc/x-ui/x-ui.db"
    db.parent.mkdir(parents=True)
    db.write_bytes(b"all clients")
    Path(str(db) + "-wal").write_bytes(b"latest changes")
    op = str(uuid4())
    module.isolate({"operation": op, "phase": "test"}, tmp_path, run)
    assert db.read_bytes() == b"all clients"
    module.isolate({"operation": op, "phase": "test-bootstrap"}, tmp_path, run)
    assert not db.exists()
    backup = tmp_path / "var/lib/balagan/clone-isolation" / op / "test-bootstrap"
    assert (backup / "x-ui.db-wal").read_bytes() == b"latest changes"
    count = len(calls)
    module.isolate({"operation": op, "phase": "test-bootstrap"}, tmp_path, run)
    assert len(calls) == count
    assert ["docker", "update", "--restart=no", "one"] in calls


def test_cloud_error_does_not_expose_private_response():
    c = CloudImages(
        httpx.Client(
            transport=httpx.MockTransport(
                lambda r: httpx.Response(403, text="private token and credentials")
            )
        )
    )
    c.headers, c.endpoints = (
        {"X-Auth-Token": "synthetic"},
        {"compute": "https://cloud.invalid"},
    )
    with pytest.raises(InfrastructureError) as e:
        c.request("compute", "POST", "/action", json={})
    assert str(e.value) == "CLONE_COMPUTE_REQUEST_FAILED"


def test_clone_preserves_actual_source_flavor_instead_of_manifest_default(cloud):
    c = cloud
    clone = DiskClone.__new__(DiskClone)
    clone.journal, clone.source, clone.previous, clone.cloud = (
        c.journal,
        c.source,
        c.previous,
        c.api,
    )
    inputs = clone.image_inputs()
    assert inputs["clone_flavor"] == {
        "name": "source-flavor",
        "vcpus": 2,
        "ram": 4096,
        "disk": 40,
    }
    assert inputs["flavor_id"] == c.servers[c.source["server_id"]]["flavor"]["id"]
    assert c.servers[c.source["server_id"]]["status"] == "ACTIVE"


def test_final_snapshot_too_large_never_rebuilds_candidate(cloud):
    c = cloud
    image = c.api.snapshot(c.journal, c.source, c.previous, "final")
    c.images[image]["min_disk"] = 80
    with pytest.raises(InfrastructureError, match="FLAVOR_TOO_SMALL"):
        c.api.rebuild(c.journal, image)
    assert not c.journal.data.get("rebuild_intent")
    assert not any("rebuild" in (body or {}) for _, _, body in c.calls)


def test_test_runtime_reads_egress_before_emptying_database_and_releases_last(cloud):
    c = cloud
    clone = DiskClone.__new__(DiskClone)
    clone.journal, clone.source, clone.previous, clone.cloud = (
        c.journal,
        c.source,
        c.previous,
        c.api,
    )
    calls = []
    repository = Path(__file__).resolve().parents[3]

    def egress(operation, journal, *, target_host):
        assert target_host == journal.data["candidate"]["ip"]
        calls.append("egress")
        return {"file": "egress.json", "sha256": "digest"}

    clone.backend = SimpleNamespace(
        manifest=SimpleNamespace(repository=repository, terraform={"inputs": {}}),
        capture_test_egress=egress,
    )
    clone.operation = SimpleNamespace()
    clone.isolate = lambda phase: calls.append("isolate-" + phase)
    clone.remote = lambda program, payload: calls.append("remote-" + payload["phase"])
    c.api.release = lambda *args: calls.append("release")
    clone.test()
    assert calls == ["isolate-test", "egress", "remote-test-bootstrap", "release"]
    calls.clear()
    clone.test()
    assert calls == ["release"]


def test_changed_final_disk_cannot_be_promoted_after_resume(cloud):
    c = cloud
    clone = DiskClone.__new__(DiskClone)
    clone.journal, clone.cloud = c.journal, c.api
    c.journal.save(clone_final_ready=True, final_image=c.image_id)
    with pytest.raises(InfrastructureError, match="FINAL_IMAGE_CHANGED"):
        clone.final_disk()


def test_idempotent_reads_retry_transient_api_failure(monkeypatch):
    calls = []

    def handler(request):
        calls.append(request.method)
        return httpx.Response(503 if len(calls) == 1 else 200, json={"ok": True})

    c = CloudImages(httpx.Client(transport=httpx.MockTransport(handler)))
    c.headers = {"X-Auth-Token": "synthetic"}
    c.endpoints = {"compute": "https://cloud.invalid"}
    monkeypatch.setattr("control_plane.rotation_cloud.time.sleep", lambda _: None)
    assert c.request("compute", "GET", "/servers") == {"ok": True}
    assert calls == ["GET", "GET"]


@pytest.mark.parametrize("transport_error", [True, False])
def test_snapshot_post_is_not_replayed_after_uncertain_reply(transport_error):
    calls = []

    def handler(request):
        calls.append(request.method)
        if transport_error:
            raise httpx.ReadTimeout("private diagnostic")
        return httpx.Response(503, text="private diagnostic")

    c = CloudImages(httpx.Client(transport=httpx.MockTransport(handler)))
    c.headers = {"X-Auth-Token": "synthetic"}
    c.endpoints = {"compute": "https://cloud.invalid"}
    with pytest.raises(InfrastructureError, match="CLONE_COMPUTE_REQUEST_FAILED"):
        c.request("compute", "POST", "/action", json={})
    assert calls == ["POST"]


def test_expired_token_is_refreshed_after_explicit_rejection(monkeypatch):
    calls = []

    def handler(request):
        calls.append(request.headers["X-Auth-Token"])
        return httpx.Response(401 if len(calls) == 1 else 204)

    c = CloudImages(httpx.Client(transport=httpx.MockTransport(handler)))
    c.headers = {"X-Auth-Token": "old"}
    c.endpoints = {"compute": "https://cloud.invalid"}
    monkeypatch.setattr(
        c, "authenticate", lambda: c.headers.update({"X-Auth-Token": "fresh"})
    )
    assert c.request("compute", "POST", "/action", json={}) == {}
    assert calls == ["old", "fresh"]
