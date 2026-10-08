from __future__ import annotations

import copy
import json
import re
import uuid
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import pytest
import yaml
from balagan_contracts.compatibility import (
    CommandReplayOracle,
    ContractViolation,
    UnsupportedMessageType,
    ensure_known_message_type,
    is_command_transition_allowed,
    select_api_version,
)
from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import ValidationError
from openapi_spec_validator import validate

CONTRACTS = Path(__file__).resolve().parents[1]
CONTROL_SCHEMA_PATH = CONTRACTS / "control/v1/control-message.schema.json"
ENVELOPE_SCHEMA_PATH = CONTRACTS / "control/v1/envelope.schema.json"
DESCRIPTOR_SCHEMA_PATH = (
    CONTRACTS / "node-agent/v1/inbound-descriptor.schema.json"
)
CONTROL_FIXTURES = CONTRACTS / "fixtures/control"
CLIENT_CONFIG_FIXTURES = CONTRACTS / "fixtures/client-configs"
FORMAT_CHECKER = FormatChecker()


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def validator(path: Path) -> Draft202012Validator:
    schema = load_json(path)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=FORMAT_CHECKER)


def test_all_json_schemas_are_valid_draft_2020_12() -> None:
    for schema_path in CONTRACTS.rglob("*.schema.json"):
        Draft202012Validator.check_schema(load_json(schema_path))


def test_openapi_document_is_valid() -> None:
    document = yaml.safe_load(
        (CONTRACTS / "control/v1/openapi.yaml").read_text(encoding="utf-8")
    )
    validate(document)


def test_all_control_fixtures_match_known_message_schema() -> None:
    control_validator = validator(CONTROL_SCHEMA_PATH)
    fixture_paths = sorted(CONTROL_FIXTURES.rglob("*.json"))
    assert fixture_paths
    for fixture_path in fixture_paths:
        control_validator.validate(load_json(fixture_path))


def test_additive_unknown_fields_are_accepted_by_previous_major() -> None:
    fixture = load_json(
        CONTROL_FIXTURES / "v1.1/user-upsert-additive.json"
    )
    validator(CONTROL_SCHEMA_PATH).validate(fixture)


def test_user_generation_is_mandatory_for_generation_fencing() -> None:
    fixture = load_json(CONTROL_FIXTURES / "v1.0/user-upsert.json")
    del fixture["payload"]["user"]["user_generation"]
    with pytest.raises(ValidationError):
        validator(CONTROL_SCHEMA_PATH).validate(fixture)


def test_unknown_message_has_valid_envelope_but_no_fallback_action() -> None:
    fixture = load_json(CONTROL_FIXTURES / "v1.0/hello.json")
    fixture["type"] = "future.dangerous_action"
    validator(ENVELOPE_SCHEMA_PATH).validate(fixture)
    with pytest.raises(ValidationError):
        validator(CONTROL_SCHEMA_PATH).validate(fixture)
    with pytest.raises(UnsupportedMessageType):
        ensure_known_message_type(fixture)


def test_replayed_command_has_one_observable_effect() -> None:
    original = load_json(CONTROL_FIXTURES / "v1.0/user-upsert.json")
    oracle = CommandReplayOracle()
    outcomes: list[str] = []

    for delivery in range(100):
        replay = copy.deepcopy(original)
        replay["message_id"] = str(uuid.UUID(int=10_000 + delivery))
        outcomes.append(oracle.record(replay))

    assert outcomes.count("first_seen") == 1
    assert outcomes.count("duplicate") == 99


def test_same_command_id_with_changed_effect_is_integrity_error() -> None:
    original = load_json(CONTROL_FIXTURES / "v1.0/user-upsert.json")
    changed = copy.deepcopy(original)
    changed["message_id"] = str(uuid.UUID(int=20_000))
    changed["payload"]["user"]["enabled"] = False

    oracle = CommandReplayOracle()
    assert oracle.record(original) == "first_seen"
    with pytest.raises(ContractViolation, match="different effect payload"):
        oracle.record(changed)


@pytest.mark.parametrize("invalid_id", [None, "201", 0, -1, True])
def test_replay_oracle_rejects_non_numeric_command_id(invalid_id: object) -> None:
    message = load_json(CONTROL_FIXTURES / "v1.0/user-upsert.json")
    message["payload"]["command_id"] = invalid_id
    with pytest.raises(ContractViolation, match="command_id is required"):
        CommandReplayOracle().record(message)


def test_command_state_machine_matches_baseline() -> None:
    assert is_command_transition_allowed("queued", "delivered")
    assert is_command_transition_allowed("accepted", "running")
    assert is_command_transition_allowed("running", "retrying")
    assert is_command_transition_allowed("retrying", "running")
    assert is_command_transition_allowed("running", "succeeded")
    assert is_command_transition_allowed("succeeded", "succeeded")
    assert not is_command_transition_allowed("succeeded", "running")
    assert not is_command_transition_allowed("failed", "retrying")
    with pytest.raises(ContractViolation, match="unknown command state"):
        is_command_transition_allowed("partial", "running")


@pytest.mark.parametrize(
    ("core", "node", "selected"),
    [
        (["1.0", "1.1", "1.2"], ["1.0", "1.1"], "1.1"),
        (["1.0"], ["1.0", "1.1"], "1.0"),
        (["1.0"], ["2.0"], None),
    ],
)
def test_api_negotiation_selects_only_highest_common_minor(
    core: list[str], node: list[str], selected: str | None
) -> None:
    assert select_api_version(core, node) == selected


def test_legacy_descriptor_is_valid_and_loopback_only() -> None:
    descriptor = yaml.safe_load(
        (CONTRACTS / "fixtures/descriptors/de01-xhttp.yml").read_text(
            encoding="utf-8"
        )
    )
    validator(DESCRIPTOR_SCHEMA_PATH).validate(descriptor)
    parsed = urlparse(descriptor["base_url"])
    assert parsed.hostname in {"127.0.0.1", "localhost", "::1"}
    assert parsed.port == 9101


def _assert_encoded(raw_value: str, query: str) -> None:
    encoded = quote(raw_value, safe="")
    assert encoded in query


@pytest.mark.parametrize(
    "fixture_path", sorted(CLIENT_CONFIG_FIXTURES.glob("*.json"))
)
def test_synthetic_client_uri_fixture(fixture_path: Path) -> None:
    fixture = load_json(fixture_path)
    assert fixture["verification_status"] == "HAPP_IMPORT_NOT_VERIFIED"

    uri = fixture["uri"]
    expected = fixture["expected"]
    parsed = urlparse(uri)
    query = parse_qs(parsed.query, strict_parsing=True, keep_blank_values=True)

    assert parsed.scheme == expected["scheme"]
    assert parsed.scheme in {"vless", "trojan", "hysteria2"}
    assert parsed.username == fixture["uuid"]
    assert parsed.hostname == expected["hostname"]
    assert parsed.hostname.endswith(".example")
    assert parsed.port == expected["port"]
    assert parsed.fragment == quote(expected["fragment"], safe="")
    assert "+" not in parsed.query
    assert " " not in uri

    assert set(fixture["required_query_parameters"]) <= set(query)
    assert set(query) == set(expected["query"])
    custom_encoded = set(fixture.get("custom_encoded_query_parameters", []))
    for key, value in expected["query"].items():
        assert query[key] == [value]
        if key not in custom_encoded and any(
            character in value for character in "/ ,"
        ):
            _assert_encoded(value, parsed.query)

    for hostname_key in {"host", "sni"}.intersection(query):
        assert query[hostname_key][0].endswith(".example")

    forbidden_query_keys = {
        "password",
        "passwd",
        "token",
        "secret",
        "privatekey",
        "private_key",
    }
    assert not forbidden_query_keys.intersection(key.lower() for key in query)
    assert not re.search(r"\b(?:[0-9]{1,3}\.){3}[0-9]{1,3}\b", uri)


def test_happ_verification_remains_a_production_blocker() -> None:
    checklist = (CONTRACTS.parent / "docs/production-readiness.md").read_text(
        encoding="utf-8"
    )
    assert "- [ ] `HAPP_IMPORT_NOT_VERIFIED`" in checklist
