from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from control_plane.rotation_infra import (
    CloudflareDNS,
    InfrastructureBackend,
    InfrastructureError,
    Journal,
    RotationManifest,
    Terraform,
    command,
    read_json,
    write_private,
)


class FakeCoreGate:
    def prepare(self, *args):
        return "synthetic-one-use-token"

    def wait(self, *args):
        return {"status": "ok"}

    def cleanup(self, *args):
        pass


def test_clone_mode_is_immutable_per_operation_and_requires_managed_source(manifest):
    manifest.terraform["disk_clone"] = True
    backend = InfrastructureBackend(manifest, core_gate=FakeCoreGate())
    op = operation()
    with pytest.raises(InfrastructureError, match="CLONE_MANAGED_SOURCE_REQUIRED"):
        backend.source(op)
    manifest.sources["neth1"].update(
        provider="cloudcore",
        retirement_mode="managed",
        server_id=str(uuid4()),
        previous_operation_id=str(uuid4()),
    )
    assert backend.source(op)["disk_clone"] is True
    manifest.terraform["disk_clone"] = False
    assert backend.source(op)["disk_clone"] is True
    assert backend.source(operation())["disk_clone"] is False


def test_legacy_source_journal_is_never_reinterpreted_as_a_clone(manifest):
    backend = InfrastructureBackend(manifest, core_gate=FakeCoreGate())
    op = operation()
    backend.journal(op.id).save(source=dict(manifest.sources["neth1"]))
    manifest.terraform["disk_clone"] = True
    assert not backend.source(op).get("disk_clone")


def test_command_records_output_only_in_private_operation_file(tmp_path):
    log = tmp_path / "logs" / "promote.json"
    with pytest.raises(InfrastructureError, match="^EXTERNAL_COMMAND_FAILED$"):
        command(
            [sys.executable, "-c", "print('private-diagnostic'); raise SystemExit(3)"],
            cwd=tmp_path,
            output_file=log,
        )
    assert read_json(log)["stdout"].strip() == "private-diagnostic"
    assert read_json(log)["returncode"] == 3
    if os.name != "nt":
        assert log.stat().st_mode & 0o777 == 0o600
        assert log.parent.stat().st_mode & 0o777 == 0o700


@pytest.fixture
def manifest(tmp_path):
    module = tmp_path / "repo/infra/terraform/cloudcore"
    module.mkdir(parents=True)
    (module / "main.tf").write_text("terraform {}")
    (module / ".terraform.lock.hcl").write_text("# test provider lock")
    return RotationManifest(
        repository=tmp_path / "repo",
        state_root=tmp_path / "state",
        sources={
            "neth1": {
                "node_id": 1,
                "ssh_host": "source.example",
                "public_ip": "192.0.2.10",
                "dns_name": "node.example",
                "node_container": "source-agent",
                "candidate_node_container": "balagan-rotation-node-agent",
                "enabled_instance_ids": ["cdn", "reality", "xhttp"],
                "retirement_mode": "manual",
            }
        },
        terraform={
            "network_discovery": "static",
            "inputs": {"image_id": "public-image", "core_ssh_ipv4": "1.1.1.1"},
            "networks": {
                "Internet-01": {
                    "network_id": "network",
                    "subnet_id": "subnet",
                    "subnet_cidr": None,
                }
            },
        },
        cloudflare={"account_id": "account", "zone_id": "zone", "test_zone": "example"},
        ansible={
            "vars": {"rotation_test": {"core_url": "https://test-core.example"}},
            "ssh_private_key": "/run/private/key",
        },
    )


def operation(**values):
    return SimpleNamespace(
        id=uuid4(),
        source_name="neth1",
        target_node_id=1,
        attempted_networks=[],
        candidate_id=None,
        **values,
    )


def state(journal, *, identity="instance", attempt=None):
    write_private(
        journal.root / "terraform/terraform.tfstate",
        {
            "resources": [
                {
                    "mode": "managed",
                    "type": "openstack_compute_instance_v2",
                    "name": "candidate",
                    "instances": [
                        {
                            "attributes": {
                                "id": identity,
                                "metadata": {
                                    "rotation_attempt_id": attempt or journal.id
                                },
                            }
                        }
                    ],
                }
            ]
        },
    )


def test_atomic_journal_survives_reopen_and_stale_handle(tmp_path):
    identifier = str(uuid4())
    first = Journal(tmp_path, identifier)
    second = Journal(tmp_path, identifier)
    second.save(source={"id": 1})
    first.save(checkpoint=True)
    assert Journal(tmp_path, identifier).data == {
        "id": identifier,
        "source": {"id": 1},
        "checkpoint": True,
    }
    assert not (first.root / "journal.json.tmp").exists()
    if os.name == "posix":
        assert first.path.stat().st_mode & 0o777 == 0o600
        assert first.root.stat().st_mode & 0o777 == 0o700


def test_command_runs_real_process_and_redacts_failures(tmp_path):
    assert (
        command([sys.executable, "-c", "print('ready')"], cwd=tmp_path).strip()
        == "ready"
    )
    with pytest.raises(InfrastructureError) as error:
        command(
            [sys.executable, "-c", "import sys; print('private-token');sys.exit(7)"],
            cwd=tmp_path,
        )
    assert str(error.value) == "EXTERNAL_COMMAND_FAILED"
    assert "private-token" not in str(error.value)


def test_terraform_private_inputs_init_env_normalization_and_immutable(
    manifest, monkeypatch
):
    monkeypatch.setenv("OS_AUTH_URL", "https://cloud.example/identity")
    monkeypatch.setenv("OS_PASSWORD", "private-token")
    monkeypatch.setenv("TF_VAR_override", "secret")
    monkeypatch.setenv("TF_LOG", "TRACE")
    monkeypatch.setenv("TF_CLI_ARGS_apply", "-auto-approve")
    monkeypatch.setenv("TF_CLI_CONFIG_FILE", "/run/verified-mirror.tfrc")
    journal = Journal(manifest.state_root, str(uuid4()))
    terraform = Terraform(manifest, journal)
    calls = []
    monkeypatch.setattr(terraform, "run", lambda *args: calls.append(args) or "")
    inputs = {"attempt_id": journal.id, "ssh_public_keys": {"core": "public-key"}}
    terraform.prepare(inputs)
    assert "-lockfile=readonly" in calls[0]
    assert calls[0][-1] == "-backend-config=path=" + str(
        terraform.root / "terraform.tfstate"
    )
    assert terraform.env["OS_AUTH_URL"] == "https://cloud.example/identity/v3"
    assert terraform.env["OS_PASSWORD"] == "private-token"  # noqa: S105
    assert terraform.env["TF_CLI_CONFIG_FILE"] == "/run/verified-mirror.tfrc"
    assert not {"TF_VAR_override", "TF_LOG", "TF_CLI_ARGS_apply"} & terraform.env.keys()
    assert "private-token" not in (terraform.root / "inputs.tfvars.json").read_text()
    with pytest.raises(InfrastructureError, match="IMMUTABLE"):
        terraform.prepare({**inputs, "attempt_id": str(uuid4())})


def test_terraform_uncertain_create_is_never_repeated(manifest, monkeypatch):
    journal = Journal(manifest.state_root, str(uuid4()))
    journal.save(apply_intent=True)
    terraform = Terraform(manifest, journal)
    calls = []
    monkeypatch.setattr(terraform, "run", lambda *args: calls.append(args) or "")
    with pytest.raises(InfrastructureError, match="APPLY_OUTCOME_UNCERTAIN_RETAINED"):
        terraform.provision({"attempt_id": journal.id})
    assert all(call[0] == "init" for call in calls)
    with pytest.raises(InfrastructureError, match="APPLY_OUTCOME_UNCERTAIN_RETAINED"):
        terraform.destroy(None)
    assert not any(call[0] == "apply" for call in calls)


def test_terraform_resume_known_state_and_forbid_replacement(manifest, monkeypatch):
    journal = Journal(manifest.state_root, str(uuid4()))
    journal.save(apply_intent=True)
    state(journal)
    terraform = Terraform(manifest, journal)
    calls = []
    outputs = {
        "attempt_id": {"value": journal.id},
        "instance_id": {"value": "instance"},
        "public_ipv4": {"value": "192.0.2.22"},
    }

    def execute(*args):
        calls.append(args)
        if args[0] == "show":
            return json.dumps({"resource_changes": []})
        if args[0] == "output":
            return json.dumps(outputs)
        return ""

    monkeypatch.setattr(terraform, "run", execute)
    assert terraform.provision({"attempt_id": journal.id}) == {
        "id": "instance",
        "ip": "192.0.2.22",
    }
    assert len([c for c in calls if c[0] == "apply"]) == 1
    monkeypatch.setattr(
        terraform,
        "run",
        lambda *args: (
            json.dumps(
                {
                    "resource_changes": [
                        {
                            "address": Terraform.SERVER,
                            "change": {"actions": ["delete", "create"]},
                        }
                    ]
                }
            )
            if args[0] == "show"
            else ""
        ),
    )
    with pytest.raises(InfrastructureError, match="REPLACEMENT_FORBIDDEN"):
        terraform.plan()


def test_destroy_refuses_foreign_attempt_and_wrong_instance(manifest, monkeypatch):
    journal = Journal(manifest.state_root, str(uuid4()))
    terraform = Terraform(manifest, journal)
    monkeypatch.setattr(terraform, "run", lambda *args: "")
    terraform.prepare({"attempt_id": journal.id})
    state(journal, attempt=str(uuid4()))
    with pytest.raises(InfrastructureError, match="STATE_OWNER_MISMATCH"):
        terraform.destroy("instance")
    state(journal)
    with pytest.raises(InfrastructureError, match="INSTANCE_ID_MISMATCH"):
        terraform.destroy("other-instance")


def dns_server():
    records, requests = {}, []

    def respond(request):
        requests.append((request.method, request.url.path))
        path = request.url.path
        if path.endswith("/tokens/verify"):
            assert "/accounts/account/" in path
            return httpx.Response(
                200, json={"success": True, "result": {"status": "active"}}
            )
        if request.method == "GET":
            result = list(records.values())
        elif request.method in ("POST", "PATCH"):
            value = json.loads(request.content)
            records["record"] = {**value, "id": "record", "modified_on": "new"}
            result = records["record"]
        else:
            records.pop("record", None)
            result = {"id": "record"}
        return httpx.Response(200, json={"success": True, "result": result})

    client = httpx.Client(
        base_url="https://api.cloudflare.com/client/v4",
        transport=httpx.MockTransport(respond),
    )
    return (
        CloudflareDNS({"account_id": "account", "zone_id": "zone"}, client),
        records,
        requests,
    )


def test_account_token_dns_only_ownership_cas_retry_and_delete():
    dns, records, requests = dns_server()
    dns.verify_token()
    marker = "balagan-rotation:" + str(uuid4())
    created = dns.set_a("test.example", "192.0.2.22", marker)
    assert created["proxied"] is False
    dns.set_a("test.example", "192.0.2.22", marker)
    assert len([r for r in requests if r[0] == "POST"]) == 1
    with pytest.raises(InfrastructureError, match="OWNERSHIP_CONFLICT"):
        dns.delete_owned("test.example", "192.0.2.22", "other-operation")
    with pytest.raises(InfrastructureError, match="DNS_COMPARE_FAILED"):
        dns.set_a(
            "test.example",
            "192.0.2.23",
            marker,
            expected={**created, "modified_on": "stale"},
        )
    dns.set_a("test.example", "192.0.2.23", marker, expected=created)
    dns.delete_owned("test.example", "192.0.2.23", marker)
    dns.delete_owned("test.example", "192.0.2.23", marker)
    assert not records


def test_two_rotations_use_active_registry_destroy_only_previous(manifest, monkeypatch):
    backend = InfrastructureBackend(manifest, core_gate=FakeCoreGate())
    first = operation()
    first.candidate_id, first.candidate_ip = "vm-one", "192.0.2.21"
    initial = backend.source(first)
    assert initial["retirement_mode"] == "manual"
    first_journal = backend.journal(first.id)
    first_journal.save(candidate={"id": "vm-one", "ip": "192.0.2.21"})
    backend.activate_source(first, first_journal)
    second = operation()
    second.candidate_id, second.candidate_ip = "vm-two", "192.0.2.22"
    previous = backend.source(second)
    assert previous["ssh_host"] == "192.0.2.21"
    assert previous["server_id"] == "vm-one"
    assert previous["previous_operation_id"] == str(first.id)
    assert previous["retirement_mode"] == "managed"
    assert previous["node_container"] == "balagan-rotation-node-agent"
    second_journal = backend.journal(second.id)
    second_journal.save(candidate={"id": "vm-two", "ip": "192.0.2.22"})
    backend.activate_source(second, second_journal)
    deleted = []
    monkeypatch.setattr(
        Terraform,
        "destroy",
        lambda self, identity: deleted.append((self.journal.id, identity)),
    )
    backend.retire(second, second_journal)
    assert deleted == [(str(first.id), "vm-one")]
    assert backend.source(second)["server_id"] == "vm-one"
    assert backend.source(first)["retirement_mode"] == "manual"
    active = read_json(manifest.state_root / "active-sources/neth1.json")
    assert active["server_id"] == "vm-two"
    assert "test_hostname" not in active


def test_source_ssh_mutation_requires_approval(manifest):
    backend = InfrastructureBackend(manifest, core_gate=FakeCoreGate())
    op = operation(approved_by=None)
    journal = backend.journal(op.id)
    with pytest.raises(InfrastructureError, match="APPROVAL_REQUIRED"):
        backend.ssh_action(op, journal, "freeze")


def fake_certificate(journal, hostname, *, wrong_key=False, expired=False):
    from datetime import UTC, datetime, timedelta

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=2))
        .not_valid_after(now + timedelta(days=-1 if expired else 10))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(hostname)]), False)
        .sign(key, hashes.SHA256())
    )
    root = journal.root / "acme/config/live" / journal.data["test_hostname"]
    root.mkdir(parents=True, exist_ok=True)
    (root / "fullchain.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    if wrong_key:
        key = ec.generate_private_key(ec.SECP256R1())
    (root / "privkey.pem").write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )


@pytest.mark.parametrize("invalid", [None, "hostname", "key", "expired", "command"])
def test_acme_dns01_private_credentials_and_certificate_validation(
    manifest, monkeypatch, invalid
):
    import control_plane.rotation_infra as infra

    manifest.acme.update(email="operator@example.invalid")
    backend = InfrastructureBackend(manifest, core_gate=FakeCoreGate())
    journal = backend.journal(uuid4())
    journal.save(test_hostname="test-random.example")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "synthetic-dns-token")
    calls = []

    def execute(args, **kwargs):
        calls.append(args)
        credentials = journal.root / "acme/cloudflare.ini"
        assert (
            credentials.read_text()
            == "dns_cloudflare_api_token = synthetic-dns-token\n"
        )
        if os.name == "posix":
            assert credentials.stat().st_mode & 0o777 == 0o600
        assert "synthetic-dns-token" not in " ".join(args)
        if invalid == "command":
            raise InfrastructureError("EXTERNAL_COMMAND_FAILED")
        fake_certificate(
            journal,
            "foreign.example" if invalid == "hostname" else "test-random.example",
            wrong_key=invalid == "key",
            expired=invalid == "expired",
        )
        return ""

    monkeypatch.setattr(infra, "command", execute)
    if invalid:
        with pytest.raises(InfrastructureError):
            backend.issue_test_certificate(journal)
        assert "test_tls" not in journal.data
    else:
        tls = backend.issue_test_certificate(journal)
        assert Path(tls["certificate"]).parts[-2:] == (
            "test-random.example",
            "fullchain.pem",
        )
        backend.issue_test_certificate(journal)
        assert "--keep-until-expiring" in calls[-1]
        assert calls[-1][-1] == "test-random.example"
    assert not (journal.root / "acme/cloudflare.ini").exists()


def test_ssh_readiness_retries_authenticated_candidate_on_port22(manifest, monkeypatch):
    import control_plane.rotation_infra as infra

    manifest.sources["neth1"]["ssh_port"] = 2222
    backend = InfrastructureBackend(manifest, core_gate=FakeCoreGate())
    op = operation()
    journal = backend.journal(op.id)
    journal.save(candidate={"id": "vm", "ip": "192.0.2.22"})
    calls = []

    def execute(args, **kwargs):
        calls.append(args)
        if len(calls) < 3:
            raise InfrastructureError("EXTERNAL_COMMAND_FAILED")
        return ""

    monkeypatch.setattr(infra, "command", execute)
    monkeypatch.setattr(infra.time, "sleep", lambda _: None)
    assert backend.wait_for_ssh(op, journal)
    assert len(calls) == 3
    assert calls[-1][-4:] == ["-p", "22", "root@192.0.2.22", "true"]


@pytest.mark.parametrize(
    "payload,status",
    [
        (b"aHRtbA==", 200),
        (b"<html>wrong server</html>", 200),
        (b"", 302),
        (b"", 503),
        (b"dmxlc3M6Ly9hQG5vZGU6NDQz", 200),
    ],
)
def test_https_subscription_fails_closed(manifest, monkeypatch, payload, status):
    import control_plane.rotation_infra as infra

    client_type = httpx.Client
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(status, content=payload)

    monkeypatch.setattr(
        infra.httpx,
        "Client",
        lambda **kwargs: client_type(**kwargs, transport=httpx.MockTransport(respond)),
    )
    monkeypatch.setattr(infra.time, "sleep", lambda _: None)
    with pytest.raises(InfrastructureError, match="TEST_SUBSCRIPTION_NOT_READY"):
        InfrastructureBackend(manifest, core_gate=FakeCoreGate()).check_subscription(
            "https://test.example/sub/private"
        )
    assert len(calls) == 20


def test_https_subscription_retries_then_accepts_two_native_links(
    manifest, monkeypatch
):
    import base64

    import control_plane.rotation_infra as infra

    client_type = httpx.Client
    calls = []

    def respond(request):
        calls.append(request)
        if len(calls) == 1:
            raise httpx.ConnectError("DNS not propagated", request=request)
        return httpx.Response(
            200,
            content=base64.b64encode(
                b"vless://user@test.example:443?security=reality\nvless://user@test.example:443?type=xhttp\n"
            ),
        )

    def client(**kwargs):
        assert kwargs["trust_env"] is False
        assert kwargs["follow_redirects"] is False
        assert "verify" not in kwargs  # httpx defaults to certificate verification.
        return client_type(**kwargs, transport=httpx.MockTransport(respond))

    monkeypatch.setattr(infra.httpx, "Client", client)
    monkeypatch.setattr(infra.time, "sleep", lambda _: None)
    InfrastructureBackend(manifest, core_gate=FakeCoreGate()).check_subscription(
        "https://test.example/sub/private"
    )
    assert len(calls) == 2


def test_cleanup_restores_registry_after_pre_switch_freeze(manifest, monkeypatch):
    backend = InfrastructureBackend(manifest, core_gate=FakeCoreGate())
    op = operation(approved_by=123)
    op.candidate_id, op.candidate_ip = "candidate", "192.0.2.22"
    source = backend.source(op)
    journal = backend.journal(op.id)
    journal.save(
        candidate={"id": op.candidate_id, "ip": op.candidate_ip}, freeze_intent=True
    )
    calls = []
    monkeypatch.setattr(
        backend, "ssh_action", lambda op, journal, action: calls.append(action) or True
    )
    monkeypatch.setattr(
        Terraform, "destroy", lambda self, identity: calls.append("destroy:" + identity)
    )
    backend.cleanup_candidate(op, journal)
    assert calls == ["stop_candidate", "restore_source", "destroy:candidate"]
    assert read_json(manifest.state_root / "active-sources/neth1.json") == source


def test_registry_restore_refuses_foreign_rotation(manifest):
    backend = InfrastructureBackend(manifest, core_gate=FakeCoreGate())
    op = operation()
    backend.source(op)
    journal = backend.journal(op.id)
    registry = manifest.state_root / "active-sources/neth1.json"
    write_private(
        registry, {"previous_operation_id": str(uuid4()), "server_id": "foreign"}
    )
    with pytest.raises(InfrastructureError, match="ACTIVE_SOURCE_CONFLICT"):
        backend.restore_active_source(op, journal)
    assert read_json(registry)["server_id"] == "foreign"


def test_rollback_refuses_source_after_retirement_started(manifest):
    backend = InfrastructureBackend(manifest, core_gate=FakeCoreGate())
    previous = backend.journal(uuid4())
    previous.save(destroy_intent=True)
    manifest.sources["neth1"].update(
        retirement_mode="managed", previous_operation_id=previous.id
    )
    op = operation()
    with pytest.raises(InfrastructureError, match="ROLLBACK_FORBIDDEN"):
        backend.validate_rollback(op, backend.journal(op.id))


def test_cleanup_checks_dns_rollback_before_any_destruction(manifest, monkeypatch):
    backend = InfrastructureBackend(manifest, core_gate=FakeCoreGate())
    op = operation()
    journal = backend.journal(op.id)
    journal.save(
        dns_switch_intent=True, production_dns_before={"content": "192.0.2.10"}
    )
    monkeypatch.setattr(
        backend,
        "dns",
        lambda: SimpleNamespace(lookup=lambda _: {"content": "192.0.2.22"}),
    )
    monkeypatch.setattr(
        Terraform, "destroy", lambda *args: pytest.fail("unsafe destruction")
    )
    with pytest.raises(InfrastructureError, match="DNS_ROLLBACK_REQUIRED"):
        backend.cleanup_candidate(op, journal)


@pytest.mark.parametrize("failure", [None, "direct_a", "loop", "wrong_ip", "missing"])
def test_all_public_destination_aliases_must_chain_to_current_source(
    manifest, monkeypatch, failure
):
    import dns.resolver

    source = manifest.sources["neth1"]
    source["public_aliases"] = ["one.example", "two.example"]
    calls = []

    def resolve(name, kind, **kwargs):
        calls.append((name, kind))
        if failure == "direct_a" and name == "two.example":
            raise dns.resolver.NoAnswer
        if kind == "A":
            return [
                SimpleNamespace(
                    address="192.0.2.99"
                    if failure == "wrong_ip"
                    else source["public_ip"]
                )
            ]
        target = "intermediate.example" if name == "two.example" else source["dns_name"]
        if failure == "loop":
            target = name
        return [SimpleNamespace(target=target + ".")]

    monkeypatch.setattr(dns.resolver, "resolve", resolve)
    if failure == "missing":
        source.pop("public_aliases")
    backend = InfrastructureBackend(manifest, core_gate=FakeCoreGate())
    op = operation()
    if failure:
        with pytest.raises(InfrastructureError):
            backend.preflight_source(op, backend.journal(op.id))
    else:
        backend.preflight_source(op, backend.journal(op.id))
        assert ("one.example", "CNAME") in calls
        assert ("two.example", "CNAME") in calls
        assert (source["dns_name"], "A") in calls


def test_test_cleanup_scrubs_private_receipts_and_keeps_production_snapshot(manifest):
    backend = InfrastructureBackend(manifest, core_gate=FakeCoreGate())
    journal = backend.journal(uuid4())
    receipt = journal.root / "artifacts" / journal.id / "bootstrap.json"
    write_private(
        receipt, {"test_subscription_url": "https://test.example/sub/private"}
    )
    write_private(journal.root / "vars.json", {"enrollment_token": "synthetic"})
    write_private(journal.root / "acme/config/key.json", {"private_key": "synthetic"})
    snapshot = receipt.with_name("capture.tar.gz")
    snapshot.write_bytes(b"private production rollback snapshot")
    backend.scrub_test_secrets(journal)
    backend.scrub_test_secrets(journal)
    assert not receipt.exists()
    assert not (journal.root / "vars.json").exists()
    assert not (journal.root / "acme").exists()
    assert snapshot.read_bytes() == b"private production rollback snapshot"
    assert backend.journal(journal.id).data["test_secrets_removed"]


@pytest.mark.parametrize("bad_receipt", [False, True])
@pytest.mark.parametrize(
    "bad_probe", [None, "missing", "transport", "direct", "hash", "malformed", "core"]
)
def test_provision_requires_owned_native_receipt_and_readiness_order(
    manifest, monkeypatch, bad_receipt, bad_probe
):
    backend = InfrastructureBackend(manifest, core_gate=FakeCoreGate())
    op = operation()
    journal = backend.journal(op.id)
    calls = []
    dns, _, _ = dns_server()
    monkeypatch.setattr(backend, "dns", lambda: dns)
    monkeypatch.setattr(
        backend,
        "capture_test_egress",
        lambda *args: {"file": "private-egress", "sha256": "test-egress-hash"},
    )
    monkeypatch.setattr(
        Terraform,
        "provision",
        lambda self, inputs: (
            {"id": "candidate", "ip": "192.0.2.22"}
            if inputs["ssh_allowed_cidrs"] == ["1.1.1.1/32"]
            else pytest.fail("candidate SSH is not restricted to Core")
        ),
    )
    monkeypatch.setattr(
        backend, "issue_test_certificate", lambda _: calls.append("certificate")
    )
    monkeypatch.setattr(
        backend, "wait_for_ssh", lambda *args: calls.append("candidate_ssh") or True
    )

    def bootstrap(operation, journal, name):
        calls.append(name)
        write_private(
            journal.root / "artifacts" / journal.id / "bootstrap.json",
            {
                "rotation_id": str(uuid4()) if bad_receipt else journal.id,
                "test_subscription_url": "https://"
                + journal.data["test_hostname"]
                + "/sub/native-token",
            },
        )
        write_private(
            journal.root / "artifacts" / journal.id / "test-vpn-check.json",
            {
                "rotation_id": journal.id,
                "egress_sha256": "test-egress-hash",
                "passed": [
                    {"transport": "tcp", "http_status": 200, "exit_ip": "1.1.1.1"},
                    {"transport": "xhttp", "http_status": 200, "exit_ip": "1.1.1.1"},
                ],
            },
        )
        path = journal.root / "artifacts" / journal.id / "test-vpn-check.json"
        if bad_probe == "missing":
            path.unlink()
        elif bad_probe and bad_probe != "core":
            probe = read_json(path)
            if bad_probe == "transport":
                probe["passed"].pop()
            elif bad_probe == "direct":
                probe["passed"][0]["exit_ip"] = "192.0.2.22"
            elif bad_probe == "hash":
                probe["egress_sha256"] = "wrong"
            elif bad_probe == "malformed":
                probe["passed"][0]["exit_ip"] = "invalid-ip"
            write_private(path, probe)
        return True

    monkeypatch.setattr(backend, "playbook", bootstrap)
    monkeypatch.setattr(
        backend, "check_subscription", lambda _: calls.append("https_bundle")
    )
    monkeypatch.setattr(
        backend,
        "preflight_source",
        lambda *args: pytest.fail("no source preflight before approval"),
    )
    monkeypatch.setattr(
        backend,
        "ssh_action",
        lambda *args: pytest.fail("no source SSH before approval"),
    )
    if bad_probe == "core":

        def fail_gate(*args):
            raise InfrastructureError("TEST_CORE_READINESS_TIMEOUT")

        monkeypatch.setattr(backend.core_gate, "wait", fail_gate)
    if bad_receipt:
        with pytest.raises(
            InfrastructureError, match="INVALID_TEST_SUBSCRIPTION_RECEIPT"
        ):
            backend.provision(op, journal)
        assert calls == ["certificate", "candidate_ssh", "bootstrap"]
    elif bad_probe == "core":
        with pytest.raises(InfrastructureError, match="TEST_CORE_READINESS_TIMEOUT"):
            backend.provision(op, journal)
        assert calls == ["certificate", "candidate_ssh", "bootstrap", "https_bundle"]
    elif bad_probe:
        with pytest.raises(InfrastructureError, match="TEST_HELSINKI_NOT_VERIFIED"):
            backend.provision(op, journal)
    else:
        result = backend.provision(op, journal)
        assert result["url"].endswith("/sub/native-token")
        assert calls == ["certificate", "candidate_ssh", "bootstrap", "https_bundle"]


def test_fixed_host_handoff_preserves_restart_and_forwarding_without_real_commands(
    tmp_path, monkeypatch
):
    import importlib.util
    import io

    path = Path(__file__).parents[3] / "infra/node-rotation-worker/host_action.py"
    spec = importlib.util.spec_from_file_location("rotation_host_action_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "Path", lambda _: tmp_path / "handoff")
    calls = []

    def run(*args, **kwargs):
        if "DNAT" in args:
            assert "-p" in args and args[args.index("-p") + 1] == "tcp"
        calls.append(args)
        output = ""
        if args[:2] == ("docker", "inspect"):
            output = json.dumps(
                [
                    {
                        "HostConfig": {
                            "RestartPolicy": {
                                "Name": "on-failure",
                                "MaximumRetryCount": 7,
                            }
                        }
                    }
                ]
            )
        if args[:2] == ("sysctl", "-n"):
            output = "0\n"
        return SimpleNamespace(stdout=output, returncode=1 if "-C" in args else 0)

    monkeypatch.setattr(module, "run", run)
    payload = {
        "id": str(uuid4()),
        "candidate_ip": "192.0.2.22",
        "panel_port": 2053,
        "node_container": "source-agent",
        "candidate_container": "candidate-agent",
    }
    for action in ("freeze", "drain", "restore_source"):
        monkeypatch.setattr(
            module.sys, "stdin", io.StringIO(json.dumps({**payload, "action": action}))
        )
        module.main()
    assert ("sysctl", "-w", "net.ipv4.ip_forward=1") in calls
    assert ("sysctl", "-w", "net.ipv4.ip_forward=0") in calls
    assert ("docker", "update", "--restart=on-failure:7", "source-agent") in calls
    calls.clear()
    monkeypatch.setattr(
        module.sys,
        "stdin",
        io.StringIO(json.dumps({**payload, "action": "stop_candidate"})),
    )
    module.main()
    assert calls == [("docker", "container", "ls", "-a", "--format", "{{.Names}}")]


@pytest.mark.parametrize(
    "invalid", [None, "10.0.0.1", "::1", "core.example", "1.1.1.1/32"]
)
def test_core_only_ssh_rejects_invalid_core_before_external_calls(
    manifest, monkeypatch, invalid
):
    backend = InfrastructureBackend(manifest, core_gate=FakeCoreGate())
    manifest.terraform["inputs"]["core_ssh_ipv4"] = invalid
    monkeypatch.setattr(
        backend,
        "capture_test_egress",
        lambda *args: pytest.fail("SSH before Core address validation"),
    )
    op = operation()
    with pytest.raises(InfrastructureError, match="CORE_SSH_IPV4_REQUIRED"):
        backend.provision(op, backend.journal(op.id))


def test_resume_keeps_original_tfvars_when_core_policy_changes(manifest, monkeypatch):
    backend = InfrastructureBackend(manifest, core_gate=FakeCoreGate())
    op = operation()
    journal = backend.journal(op.id)
    journal.save(network="Internet-01")
    saved = {
        "attempt_id": journal.id,
        "image_id": "old-image",
        "network_name": "Internet-01",
        "network_id": "network",
        "subnet_id": "subnet",
        "subnet_cidr": None,
        "ssh_allowed_cidrs": ["192.0.2.1/32", "192.0.2.2/32"],
    }
    write_private(journal.root / "terraform/inputs.tfvars.json", saved)
    state(journal)
    journal.save(apply_intent=True)
    monkeypatch.setattr(
        backend,
        "capture_test_egress",
        lambda *args: {"file": "private", "sha256": "hash"},
    )

    def stop_after_inputs(self, inputs):
        assert inputs == saved
        assert "core_ssh_ipv4" not in inputs
        raise InfrastructureError("TEST_STOP_BEFORE_APPLY")

    monkeypatch.setattr(Terraform, "provision", stop_after_inputs)
    with pytest.raises(InfrastructureError, match="TEST_STOP_BEFORE_APPLY"):
        backend.provision(op, journal)


def test_unapplied_legacy_attempt_cannot_create_vps_with_old_ssh_policy(
    manifest, monkeypatch
):
    backend = InfrastructureBackend(manifest, core_gate=FakeCoreGate())
    op = operation()
    journal = backend.journal(op.id)
    write_private(
        journal.root / "terraform/inputs.tfvars.json",
        {
            "attempt_id": journal.id,
            "ssh_allowed_cidrs": ["192.0.2.1/32"],
        },
    )
    monkeypatch.setattr(
        backend,
        "capture_test_egress",
        lambda *args: pytest.fail("SSH before policy check"),
    )
    with pytest.raises(
        InfrastructureError, match="LEGACY_SSH_ATTEMPT_REQUIRES_CLEANUP"
    ):
        backend.provision(op, journal)


def test_candidate_cannot_be_rented_without_core_gate(manifest, monkeypatch):
    backend = InfrastructureBackend(manifest)
    op = operation()
    monkeypatch.setattr(
        Terraform, "provision", lambda *args: pytest.fail("must not rent")
    )
    with pytest.raises(InfrastructureError, match="TEST_CORE_GATE_REQUIRED"):
        backend.provision(op, backend.journal(op.id))
