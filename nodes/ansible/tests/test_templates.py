from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined
from jsonschema import Draft202012Validator, FormatChecker
from vpn_agent.config import load_settings
from vpn_agent.uri_builder import build_client_uri

REPO = Path(__file__).resolve().parents[3]
ANSIBLE = REPO / "nodes/ansible"
TEMPLATES = ANSIBLE / "roles/vpn_agent/templates"
VARIABLES = ANSIBLE / "inventory/group_vars/vpn_nodes/vars.yml"
INBOUND_SCHEMA = REPO / "nodes/vpn-agent/schemas/inbound.schema.json"
DESCRIPTOR_SCHEMA = REPO / "contracts/node-agent/v1/inbound-descriptor.schema.json"
GOLDEN_FIXTURES = REPO / "contracts/fixtures/client-configs"
UUID = "00000000-0000-4000-8000-000000000001"


def _environment() -> Environment:
    environment = Environment(
        loader=FileSystemLoader(TEMPLATES),
        undefined=StrictUndefined,
        autoescape=False,
        keep_trailing_newline=True,
    )
    environment.filters["to_json"] = lambda value: json.dumps(value, ensure_ascii=False)
    environment.filters["comment"] = lambda _value: "# Managed by contract test"
    return environment


def _variables() -> dict:
    return yaml.safe_load(VARIABLES.read_text(encoding="utf-8"))


def _validator(path: Path) -> Draft202012Validator:
    schema = json.loads(path.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=FormatChecker())


def _render(template_name: str, agent: dict, token_file: Path) -> str:
    variables = _variables()
    return (
        _environment()
        .get_template(template_name)
        .render(
            ansible_managed="contract test",
            agent=agent,
            vpn_agent_local_backend_url=variables["vpn_agent_local_backend_url"],
            vpn_agent_local_token_file=str(token_file),
        )
    )


def test_api_ports_and_instance_ids_are_unique() -> None:
    instances = _variables()["vpn_agent_instances"]
    ports = [instance["api_port"] for instance in instances]
    instance_ids = [instance["instance_id"] for instance in instances]
    assert len(ports) == len(set(ports))
    assert len(instance_ids) == len(set(instance_ids))
    assert all(1024 <= port <= 65535 for port in ports)


def test_render_parse_schema_load_and_golden_uri(tmp_path: Path) -> None:
    inbound_validator = _validator(INBOUND_SCHEMA)
    descriptor_validator = _validator(DESCRIPTOR_SCHEMA)
    golden_names = {
        "xhttp-direct": "xhttp-direct.json",
        "xhttp-cdn": "xhttp-cdn.json",
        "grpc": "grpc.json",
        "vless-tcp": "vless-tcp.json",
        "hysteria2": "hysteria2.json",
        "trojan-grpc": "trojan-grpc.json",
    }
    token_file = tmp_path / "secrets/node_agent_token"
    token_file.parent.mkdir(parents=True)
    token_file.write_text("synthetic-local-token", encoding="utf-8")
    xui_config = tmp_path / "xui_api_config.json"
    xui_config.write_text(
        json.dumps(
            {
                "api_token": "synthetic-xui-token",
                "port": 2053,
                "web_base_path": "test",
                "local_api_url": "http://127.0.0.1:2053",
                "domain_name": "panel.example",
            }
        ),
        encoding="utf-8",
    )

    for agent in _variables()["vpn_agent_instances"]:
        agent_dir = tmp_path / "vpn-agents" / agent["instance_id"]
        agent_dir.mkdir(parents=True)
        config_text = _render("config.yml.j2", agent, token_file)
        inbound_text = _render(agent["inbound_template"], agent, token_file)
        descriptor_text = _render("inbound-descriptor.yml.j2", agent, token_file)
        (agent_dir / "config.yml").write_text(config_text, encoding="utf-8")
        (agent_dir / "inbound.yml").write_text(inbound_text, encoding="utf-8")

        config_document = yaml.safe_load(config_text)
        inbound_document = yaml.safe_load(inbound_text)
        descriptor_document = yaml.safe_load(descriptor_text)
        inbound_validator.validate(inbound_document)
        descriptor_validator.validate(descriptor_document)
        assert config_document["http"] == {
            "listen_host": "127.0.0.1",
            "listen_port": agent["api_port"],
        }
        assert config_document["heartbeat"]["enabled"] is False
        assert descriptor_document["base_url"].endswith(f":{agent['api_port']}")

        settings = load_settings(
            base_dir=tmp_path / "vpn-agents",
            agent_type=agent["instance_id"],
            xui_config_path=xui_config,
        )
        uri = build_client_uri(UUID, settings.agent.id, settings.inbound)
        parsed = urlparse(uri)
        query = parse_qs(parsed.query, strict_parsing=True, keep_blank_values=True)
        golden = json.loads(
            (GOLDEN_FIXTURES / golden_names[agent["profile"]]).read_text(
                encoding="utf-8"
            )
        )
        assert parsed.username == golden["uuid"]
        assert parsed.scheme == golden["expected"]["scheme"]
        assert parsed.hostname == golden["expected"]["hostname"]
        assert parsed.port == golden["expected"]["port"]
        for key, value in golden["expected"]["query"].items():
            assert query[key] == [value]
        expected_fragment = (
            golden["expected"]["fragment"]
            if agent["profile"] == "xhttp-cdn"
            else agent["instance_id"]
        )
        assert unquote(parsed.fragment) == expected_fragment

        if agent["profile"] == "xhttp-direct":
            xhttp = settings.inbound.xhttp
            assert xhttp is not None
            assert xhttp.sc_max_buffered_posts == 30
            assert xhttp.no_sse_header is False
            assert xhttp.uplink_chunk_size == 65536
            assert xhttp.mode == "packet-up"
            assert settings.inbound.client is not None
            assert settings.inbound.client.extra == {
                "mode": "packet-up",
                "scMaxBufferedPosts": 30,
                "scMaxEachPostBytes": 1000000,
                "scMinPostsIntervalMs": 30,
                "xmux": {
                    "hMaxRequestTimes": "120-240",
                    "hMaxReusableSecs": "60-120",
                    "hKeepAlivePeriod": 15,
                },
            }
            assert isinstance(inbound_document["inbound"]["xhttp"]["noSSEHeader"], bool)
            assert isinstance(
                inbound_document["inbound"]["xhttp"]["uplinkChunkSize"], int
            )
        if agent["profile"] == "xhttp-cdn":
            assert uri == golden["uri"]
            assert "host" not in inbound_document["inbound"]["xhttp"]
            assert inbound_document["inbound"]["xhttp"]["path"] == "/api-test"
            assert inbound_document["inbound"]["xhttp"]["xPaddingObfsMode"] is True
            assert inbound_document["inbound"]["client"]["fingerprint"] == "firefox"
            assert inbound_document["inbound"]["sockopt"] == {
                "trustedXForwardedFor": ["X-Forwarded-For"],
                "tcpKeepAliveIdle": 30,
                "tcpKeepAliveInterval": 15,
                "tcpUserTimeout": 30000,
            }
            assert inbound_document["inbound"]["client"]["extra"]["xmux"] == {
                "hMaxRequestTimes": "120-240",
                "hMaxReusableSecs": "60-120",
                "hKeepAlivePeriod": 15,
            }
            assert inbound_document["inbound"]["public_probe"] == {
                "url": "https://cdn.example/api-test",
                "expected_status": 400,
                "timeout_seconds": 8,
                "cache_seconds": 15,
            }
            assert settings.inbound.public_probe is not None
            assert settings.inbound.public_probe.expected_status == 400
        if agent["profile"] == "vless-tcp":
            assert inbound_document["inbound"]["listen"]["port"] == 10443
            assert query["flow"] == ["xtls-rprx-vision"]
            assert query["fp"] == ["qq"]
            assert inbound_document["inbound"]["reality"]["fingerprint"] == "qq"
            assert inbound_document["inbound"]["client"]["fingerprint"] == "qq"
        if agent["profile"] == "hysteria2":
            assert inbound_document["inbound"]["listen"]["port"] == 5443
            assert query["obfs"] == ["salamander"]
            assert query["obfs-password"] == ["synthetic-salamander-password"]
        if agent["profile"] == "trojan-grpc":
            assert inbound_document["inbound"]["listen"]["port"] == 6443
            assert query["serviceName"] == ["balagan-trojan-grpc"]


def test_grpc_tls_template_contains_sni() -> None:
    agent = next(
        item
        for item in _variables()["vpn_agent_instances"]
        if item["profile"] == "grpc"
    )
    rendered = yaml.safe_load(
        _render("inbound-grpc.yml.j2", agent, Path("/tmp/synthetic-token"))
    )
    assert rendered["inbound"]["tls"]["sni"] == "node.example"
    assert rendered["inbound"]["listen"]["port"] == 9443
    assert rendered["inbound"]["public"]["port"] == 9443
