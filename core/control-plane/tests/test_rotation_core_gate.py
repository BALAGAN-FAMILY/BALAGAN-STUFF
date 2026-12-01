from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from control_plane import node_rotations
from control_plane.app import create_app
from control_plane.crypto import ConfigCipher
from control_plane.enrollment import EnrollmentAuthority
from control_plane.messages import envelope
from control_plane.models import (
    Command,
    CommandOutbox,
    EnrollmentToken,
    Node,
    NodeCredential,
    NodeReport,
    UserAssignment,
    utcnow,
)
from control_plane.rotation_core_gate import CoreTestGate
from control_plane.rotation_core_gate import test_instances as instances_for
from control_plane.rotation_infra import InfrastructureError, Journal, read_json
from control_plane.schemas import EnrollmentRequest
from control_plane.services import CoreService

from .helpers import TEST_FERNET_KEY, capability_payload, validate_control_message
from .test_enrollment import _write_ca


@pytest.fixture
def gate_case(session_factory, tmp_path):
    with session_factory() as session:
        source = Node(name="neth1")
        session.add(source)
        session.commit()
        operation = node_rotations.prepare_operation(session, "neth1", 123)
        node_rotations.start_operation(session, operation.id)
        node_rotations.transition_operation(
            session, operation.id, "queued", "provisioning", {}
        )
        session.refresh(operation)
        session.expunge(operation)
    gate = CoreTestGate(session_factory)
    journal = Journal(tmp_path, str(operation.id))
    return gate, operation, journal


def register_candidate(session_factory, gate_case):
    gate, operation, journal = gate_case
    gate.prepare(operation, journal)
    with session_factory() as session:
        node = Node(
            name="rotation-test-" + journal.id,
            rotation_id=operation.id,
            connected=True,
            last_seen=utcnow(),
        )
        session.add(node)
        session.commit()
        core = CoreService(
            session,
            public_url="https://core.example",
            config_cipher=ConfigCipher(TEST_FERNET_KEY),
        )
        report = capability_payload(*sorted(instances_for(journal.id)))
        report["node_capabilities"] = ["node.probe.v1"]
        core.update_capabilities(node.id, report)
        return node.id, report


def complete_probe(session_factory, node_id, **overrides):
    with session_factory() as session:
        command = session.scalar(select(Command).where(Command.node_id == node_id))
        assert command is not None
        validate_control_message(command.payload)
        report = session.scalar(select(NodeReport).where(NodeReport.node_id == node_id))
        result = {
            "command_id": command.id,
            "status": "succeeded",
            "effects": [],
            "client_configs": [],
            "applied_revision": None,
            "probe": {
                "nonce": command.payload["payload"]["nonce"],
                "capability_hash": report.report_hash,
                "inbound_instance_ids": [
                    i["instance_id"] for i in report.payload["inbound_instances"]
                ],
            },
        }
        result["probe"].update(overrides)
        command.attempt_count = 1
        session.commit()
        CoreService(
            session,
            public_url="https://core.example",
            config_cipher=ConfigCipher(TEST_FERNET_KEY),
        ).apply_command_result(node_id, result)


def test_prepare_resume_no_raw_secret_in_database(session_factory, gate_case):
    gate, op, journal = gate_case
    raw = gate.prepare(op, journal)
    assert gate.prepare(op, journal) == raw
    with session_factory() as session:
        token = session.scalar(select(EnrollmentToken))
        assert token.rotation_id == op.id
        assert raw not in token.token_hash
        assert token.response is None
        assert session.scalar(select(func.count()).select_from(EnrollmentToken)) == 1
    assert read_json(journal.root / "core-enrollment.json")["token"] == raw


def test_gate_requires_stream_capabilities_and_dispatched_result(
    session_factory, gate_case
):
    gate, op, journal = gate_case
    assert gate.check(op, journal) is None
    node_id, _ = register_candidate(session_factory, gate_case)
    assert gate.check(op, journal) is None
    assert gate.check(op, journal) is None
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(CommandOutbox)) == 1
    complete_probe(session_factory, node_id)
    assert gate.check(op, journal)["status"] == "ok"
    with session_factory() as session:
        session.get(Node, node_id).connected = False
        session.commit()
    assert gate.check(op, journal) is None


@pytest.mark.parametrize("change", ["nonce", "capability_hash", "inbound_instance_ids"])
def test_probe_wrong_result_fails_closed(session_factory, gate_case, change):
    gate, op, journal = gate_case
    node_id, _ = register_candidate(session_factory, gate_case)
    gate.check(op, journal)
    complete_probe(
        session_factory,
        node_id,
        **{change: [] if change == "inbound_instance_ids" else "wrong"},
    )
    with pytest.raises(InfrastructureError, match="PROBE_RESULT_INVALID"):
        gate.check(op, journal)


@pytest.mark.parametrize("change", ["disconnected", "stale", "degraded", "no_feature"])
def test_unready_candidate_never_gets_probe(session_factory, gate_case, change):
    gate, op, journal = gate_case
    node_id, _ = register_candidate(session_factory, gate_case)
    with session_factory() as session:
        node = session.get(Node, node_id)
        if change == "disconnected":
            node.connected = False
        elif change == "stale":
            node.last_seen = utcnow() - timedelta(minutes=5)
        else:
            record = session.scalar(
                select(NodeReport).where(NodeReport.node_id == node_id)
            )
            report = dict(record.payload)
            if change == "no_feature":
                report["node_capabilities"] = []
            else:
                report["inbound_instances"] = [
                    dict(i, status="degraded") for i in report["inbound_instances"]
                ]
            record.payload = report
        session.commit()
    assert gate.check(op, journal) is None
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(Command)) == 0


def test_test_identity_excluded_from_user_fanout_refresh_and_reconcile(
    session_factory, gate_case
):
    node_id, _ = register_candidate(session_factory, gate_case)
    with session_factory() as session:
        core = CoreService(
            session,
            public_url="https://core.example",
            config_cipher=ConfigCipher(TEST_FERNET_KEY),
        )
        source = session.scalar(select(Node).where(Node.rotation_id.is_(None)))
        core.update_capabilities(source.id, capability_payload("real-inbound"))
        user, _ = core.create_user(telegram_id=1234)
        core.refresh_user_configs(user.id)
        core.refresh_active_user_configs()
        core.reconcile()
        assert (
            session.scalar(
                select(func.count())
                .select_from(Command)
                .where(Command.node_id == node_id)
            )
            == 0
        )
        assert len(session.scalars(select(UserAssignment)).all()) == 1
        assert core.desired_state(node_id)["assignments"] == []
        assert core.subscription_entries_for_user(user) == []


def test_cleanup_only_owned_identity_and_token(session_factory, gate_case):
    gate, op, journal = gate_case
    node_id, _ = register_candidate(session_factory, gate_case)
    gate.check(op, journal)
    gate.cleanup(op, journal)
    gate.cleanup(op, journal)
    with session_factory() as session:
        assert session.get(Node, op.target_node_id).name == "neth1"
        assert session.get(Node, node_id) is None
        for model in (
            EnrollmentToken,
            Command,
            CommandOutbox,
            NodeReport,
            NodeCredential,
        ):
            assert session.scalar(select(func.count()).select_from(model)) == 0
    assert not (journal.root / "core-enrollment.json").exists()


def test_probe_flows_through_actual_core_websocket(
    engine, session_factory, settings, gate_case
):
    gate, op, journal = gate_case
    node_id, report = register_candidate(session_factory, gate_case)
    app = create_app(settings, engine=engine)
    with TestClient(app) as client:
        with client.websocket_connect(
            "/control/v1/stream", headers={"x-balagan-node-id": str(node_id)}
        ) as ws:
            ws.send_json(
                envelope(
                    node_id=node_id,
                    message_type="hello",
                    payload={
                        "supported_api_versions": ["1.0"],
                        "preferred_api_version": "1.0",
                        "last_applied_revision": 0,
                        "features": ["commands.v1", "result_ack.v1"],
                    },
                )
            )
            assert ws.receive_json()["type"] == "hello_ack"
            assert gate.check(op, journal) is None
            ws.send_json(
                envelope(
                    node_id=node_id, message_type="capability_report", payload=report
                )
            )
            command = ws.receive_json()
            assert command["type"] == "command"
            validate_control_message(command)
            ws.send_json(
                envelope(
                    node_id=node_id,
                    message_type="command_result",
                    payload={
                        "command_id": command["payload"]["command_id"],
                        "status": "succeeded",
                        "effects": [],
                        "client_configs": [],
                        "applied_revision": None,
                        "probe": {
                            "nonce": command["payload"]["nonce"],
                            "capability_hash": report["capability_hash"],
                            "inbound_instance_ids": sorted(instances_for(journal.id)),
                        },
                    },
                )
            )
            assert ws.receive_json()["type"] == "result_ack"
            assert gate.check(op, journal)["status"] == "ok"
            gate.cleanup(op, journal)
            ws.send_json(
                envelope(node_id=node_id, message_type="heartbeat", payload={})
            )
            from starlette.websockets import WebSocketDisconnect

            with pytest.raises(WebSocketDisconnect):
                ws.receive_json()


def test_enrollment_binds_rotation_before_capability_fanout(
    session_factory, gate_case, tmp_path
):
    gate, op, journal = gate_case
    raw = gate.prepare(op, journal)
    cert, private = _write_ca(tmp_path)
    key = ec.generate_private_key(ec.SECP256R1())
    csr = (
        x509.CertificateSigningRequestBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "candidate")]))
        .sign(key, hashes.SHA256())
        .public_bytes(serialization.Encoding.PEM)
        .decode()
    )
    request = EnrollmentRequest.model_validate(
        {
            "schema_version": "1.0",
            "api_version": "1.0",
            "message_id": str(uuid4()),
            "timestamp": utcnow(),
            "enrollment_token": raw,
            "request_nonce": "synthetic-rotation-nonce",
            "csr_pem": csr,
            "node": {
                "requested_name": "rotation-test-" + journal.id,
                "node_agent_version": "test",
                "os": {},
            },
        }
    )
    with session_factory() as session:
        authority = EnrollmentAuthority(
            session,
            ca_certificate_path=cert,
            ca_private_key_path=private,
            public_url="https://core.example",
            certificate_lifetime_days=1,
        )
        from control_plane.services import InvalidTransition

        with pytest.raises(InvalidTransition, match="scope mismatch"):
            authority.enroll(request)
        response = authority.enroll(request, rotation_test=True)
        assert authority.enroll(request, rotation_test=True) == response
        node = session.get(Node, response["node_id"])
        assert node.rotation_id == op.id
        assert node.role == "rotation_test"
        assert node.id != op.target_node_id
        assert (
            response["endpoints"]["control_stream"]
            == "wss://core.example/control/v1/stream"
        )
    gate.cleanup(op, journal)


def test_expired_token_and_lost_private_state_fail_closed(session_factory, gate_case):
    gate, op, journal = gate_case
    gate.prepare(op, journal)
    with session_factory() as session:
        session.scalar(select(EnrollmentToken)).expires_at = utcnow() - timedelta(
            seconds=1
        )
        session.commit()
    with pytest.raises(InfrastructureError, match="ENROLLMENT_EXPIRED"):
        gate.prepare(op, journal)
    (journal.root / "core-enrollment.json").unlink()
    with pytest.raises(InfrastructureError, match="ENROLLMENT_STATE_LOST"):
        gate.prepare(op, journal)


def test_cancelled_rotation_cannot_prepare_or_complete_probe(
    session_factory, gate_case
):
    gate, op, journal = gate_case
    register_candidate(session_factory, gate_case)
    with session_factory() as session:
        node_rotations.cancel_operation(session, op.id, 123)
    with pytest.raises(InfrastructureError, match="NOT_PROVISIONING"):
        gate.prepare(op, journal)
    with pytest.raises(InfrastructureError, match="NOT_PROVISIONING"):
        gate.check(op, journal)
    gate.cleanup(op, journal)


def test_resume_after_old_success_requires_fresh_round_trip(session_factory, gate_case):
    gate, op, journal = gate_case
    node_id, _ = register_candidate(session_factory, gate_case)
    gate.check(op, journal)
    complete_probe(session_factory, node_id)
    assert gate.check(op, journal)["status"] == "ok"
    with session_factory() as session:
        command = session.scalar(select(Command).where(Command.node_id == node_id))
        command.deadline = utcnow() - timedelta(seconds=1)
        session.commit()
    assert gate.check(op, journal) is None
    with session_factory() as session:
        commands = session.scalars(
            select(Command).where(Command.node_id == node_id).order_by(Command.id)
        ).all()
        assert len(commands) == 2
        assert (
            commands[0].payload["payload"]["nonce"]
            != commands[1].payload["payload"]["nonce"]
        )
        assert commands[1].status == "queued"


@pytest.mark.parametrize(
    "response_kind", ["supported", "old_core", "no_isolation", "invalid"]
)
def test_worker_checks_core_isolation_before_issuing_token(
    session_factory, gate_case, tmp_path, monkeypatch, response_kind
):
    import httpx
    from control_plane import rotation_core_gate as module

    gate, op, journal = gate_case
    ca, _ = _write_ca(tmp_path)
    gate = CoreTestGate(session_factory, public_url="https://core.example", ca_path=ca)

    def response(url, **kwargs):
        assert url == "https://core.example/control/v1/features"
        assert kwargs["follow_redirects"] is False
        request = httpx.Request("GET", url)
        if response_kind == "old_core":
            return httpx.Response(404, request=request)
        if response_kind == "invalid":
            return httpx.Response(200, request=request, text="not json")
        return httpx.Response(
            200,
            request=request,
            json={
                "features": ["rotation_test_identity.v1"]
                if response_kind == "supported"
                else []
            },
        )

    monkeypatch.setattr(module.httpx, "get", response)
    if response_kind == "supported":
        assert gate.prepare(op, journal)
    else:
        with pytest.raises(InfrastructureError, match="ISOLATION_UNAVAILABLE"):
            gate.prepare(op, journal)
        with session_factory() as session:
            assert (
                session.scalar(select(func.count()).select_from(EnrollmentToken)) == 0
            )


def test_core_advertises_isolation_contract(engine, settings):
    with TestClient(create_app(settings, engine=engine)) as client:
        response = client.get("/control/v1/features")
        assert response.status_code == 200
        assert "rotation_test_identity.v1" in response.json()["features"]
