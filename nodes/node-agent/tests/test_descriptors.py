from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from node_agent.descriptors import DescriptorError, DescriptorLoader

REPO = Path(__file__).resolve().parents[3]


def _document(token_file: Path, instance_id: str = "test-xhttp") -> dict:
    return {
        "descriptor_version": "1.0",
        "instance_id": instance_id,
        "inbound_type": "xray-vless",
        "profile": "xhttp-direct",
        "adapter": "legacy_vpn_agent_v0",
        "base_url": "http://127.0.0.1:9101",
        "token_file": str(token_file),
        "config_schema": "balagan://schemas/inbounds/xhttp/1.0.0",
        "capabilities": ["user.create", "user.delete", "client_config.get"],
    }


def test_bundled_descriptor_schema_matches_authoritative_contract() -> None:
    authoritative = json.loads(
        (REPO / "contracts/node-agent/v1/inbound-descriptor.schema.json").read_text(
            encoding="utf-8"
        )
    )
    bundled = json.loads(
        (
            REPO
            / "nodes/node-agent/src/node_agent/schemas/inbound-descriptor.schema.json"
        ).read_text(encoding="utf-8")
    )
    assert bundled == authoritative


def test_discovery_loads_yaml_and_json_and_sorts_instances(tmp_path: Path) -> None:
    token = tmp_path / "token"
    token.write_text("synthetic", encoding="utf-8")
    (tmp_path / "b.yml").write_text(
        yaml.safe_dump(_document(token, "b-instance")), encoding="utf-8"
    )
    (tmp_path / "a.json").write_text(
        json.dumps(_document(token, "a-instance")), encoding="utf-8"
    )
    descriptors = DescriptorLoader().discover(tmp_path)
    assert [descriptor.instance_id for descriptor in descriptors] == [
        "a-instance",
        "b-instance",
    ]


def test_descriptor_rejects_non_loopback_and_invalid_port(tmp_path: Path) -> None:
    token = tmp_path / "token"
    document = _document(token)
    document["base_url"] = "http://vpn-node.example:9101"
    path = tmp_path / "bad.yml"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    with pytest.raises(DescriptorError):
        DescriptorLoader().load(path)

    document["base_url"] = "http://127.0.0.1:99999"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    with pytest.raises(DescriptorError):
        DescriptorLoader().load(path)


def test_descriptor_rejects_symlink(tmp_path: Path) -> None:
    token = tmp_path / "token"
    target = tmp_path / "target.yml"
    target.write_text(yaml.safe_dump(_document(token)), encoding="utf-8")
    link = tmp_path / "link.yml"
    link.symlink_to(target)
    with pytest.raises(DescriptorError, match="symlink"):
        DescriptorLoader().load(link)


def test_duplicate_instance_id_is_rejected(tmp_path: Path) -> None:
    token = tmp_path / "token"
    for name in ("one.yml", "two.yml"):
        (tmp_path / name).write_text(
            yaml.safe_dump(_document(token, "same-instance")), encoding="utf-8"
        )
    with pytest.raises(DescriptorError, match="duplicate"):
        DescriptorLoader().discover(tmp_path)


@pytest.mark.parametrize("instance_id", [
    "rotation-test-067385ce-a27c-4950-9f7f-7b3aa9b84985-self-steal-reality",
    "rotation-test-067385ce-a27c-4950-9f7f-7b3aa9b84985-self-steal-xhttp",
    "x" * 128,
])
def test_full_rotation_identity_fits_core_instance_id_contract(tmp_path, instance_id):
    token = tmp_path / "token"
    path = tmp_path / "rotation.yml"
    path.write_text(yaml.safe_dump(_document(token, instance_id)), encoding="utf-8")
    assert DescriptorLoader().load(path).instance_id == instance_id


def test_descriptor_rejects_identity_exceeding_database_limit(tmp_path):
    path = tmp_path / "too-long.yml"
    path.write_text(yaml.safe_dump(_document(tmp_path / "token", "x" * 129)), encoding="utf-8")
    with pytest.raises(DescriptorError, match="too long"):
        DescriptorLoader().load(path)
