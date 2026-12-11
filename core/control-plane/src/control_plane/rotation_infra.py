"""Privileged rotation operations. Imported only by the standalone worker."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import secrets
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx


class InfrastructureError(RuntimeError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def private_directory(path: Path) -> Path:
    if path.is_symlink():
        raise InfrastructureError("UNSAFE_STATE_PATH")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


def write_private(path: Path, value: Any) -> None:
    private_directory(path.parent)
    temporary = path.with_name(path.name + ".tmp")
    if temporary.is_symlink() or path.is_symlink():
        raise InfrastructureError("UNSAFE_STATE_PATH")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        json.dump(value, stream, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.chmod(0o600)
    os.replace(temporary, path)
    if os.name == "posix":
        descriptor = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


class Journal:
    """Private volume checkpoints; never stores credentials in audit/DB errors."""

    def __init__(self, root: Path, operation_id: str):
        from uuid import UUID

        self.id = str(UUID(operation_id))
        self.root = private_directory(root / self.id)
        self.path = self.root / "journal.json"
        self.data = read_json(self.path) if self.path.exists() else {"id": self.id}
        if self.data.get("id") != self.id:
            raise InfrastructureError("STATE_OWNER_MISMATCH")

    def save(self, **values: Any) -> None:
        if self.path.exists():
            self.data = read_json(self.path)
        self.data.update(values)
        write_private(self.path, self.data)

    def once(self, name: str, action):
        if name in self.data:
            return self.data[name]
        result = action()
        self.save(**{name: result})
        return result


@dataclass(frozen=True)
class RotationManifest:
    repository: Path
    state_root: Path
    sources: dict[str, dict[str, Any]]
    terraform: dict[str, Any]
    cloudflare: dict[str, Any]
    ansible: dict[str, Any]
    acme: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> RotationManifest:
        import yaml

        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        manifest = cls(
            repository=Path(data["repository"]).resolve(),
            state_root=Path(data["state_root"]).resolve(),
            sources=data["sources"],
            terraform=data["terraform"],
            cloudflare=data["cloudflare"],
            ansible=data["ansible"],
            acme=data.get("acme", {}),
        )
        if not manifest.acme.get("email"):
            raise InfrastructureError("ACME_EMAIL_REQUIRED")
        if not isinstance(manifest.terraform.get("disk_clone", False), bool):
            raise InfrastructureError("DISK_CLONE_MODE_INVALID")
        if manifest.terraform.get("network_discovery", "all_public") not in {
            "all_public",
            "static",
        }:
            raise InfrastructureError("NETWORK_DISCOVERY_MODE_INVALID")
        if not re.fullmatch(
            r"[a-z0-9]+(?:[.-][a-z0-9]+)*", manifest.cloudflare["test_zone"]
        ):
            raise InfrastructureError("INVALID_TEST_ZONE")
        for source in manifest.sources.values():
            if not source.get("enabled_instance_ids") or not source.get("node_id"):
                raise InfrastructureError("SOURCE_IDENTITY_REQUIRED")
            for name in ("node_container", "candidate_node_container"):
                if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", source[name]):
                    raise InfrastructureError("INVALID_CONTAINER_NAME")
            if source.get("retirement_mode", "manual") == "managed":
                if not source.get("previous_operation_id") or not source.get(
                    "server_id"
                ):
                    raise InfrastructureError("RETIREMENT_STATE_REQUIRED")
        test_url = manifest.ansible["vars"]["rotation_test"]["core_url"]
        if test_url.rstrip("/") != data.get("production_core_url", "").rstrip("/"):
            raise InfrastructureError("TEST_CORE_MUST_BE_PRODUCTION")
        test = manifest.ansible["vars"]["rotation_test"]
        parsed = urlsplit(test_url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.path not in ("", "/")
            or not Path(test.get("ca_certificate", "")).is_file()
            or test.get("enrollment_token")
        ):
            raise InfrastructureError("TEST_CORE_TRUST_REQUIRED")
        from cryptography import x509

        try:
            x509.load_pem_x509_certificate(Path(test["ca_certificate"]).read_bytes())
        except (OSError, ValueError):
            raise InfrastructureError("TEST_CORE_TRUST_REQUIRED") from None
        return manifest


def command(
    arguments: list[str],
    *,
    cwd: Path,
    env=None,
    stdin=None,
    timeout: int = 1800,
    output_file: Path | None = None,
) -> str:
    # Keep subprocess output out of process logs/errors; tools can print tokens.
    try:
        result = subprocess.run(  # noqa: S603
            arguments,
            cwd=cwd,
            env=env,
            input=stdin,
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise InfrastructureError("EXECUTION_INTERRUPTED") from None
    if output_file is not None:
        write_private(
            output_file,
            {
                "returncode": result.returncode,
                "stdout": result.stdout,
                "stderr": result.stderr,
            },
        )
    if result.returncode:
        raise InfrastructureError("EXTERNAL_COMMAND_FAILED")
    return result.stdout


class Terraform:
    SERVER = "openstack_compute_instance_v2.candidate"

    def __init__(self, manifest: RotationManifest, journal: Journal):
        self.manifest, self.journal = manifest, journal
        self.root = private_directory(journal.root / "terraform")
        self.env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("TF_VAR_")
        }
        auth = self.env.get("OS_AUTH_URL", "").rstrip("/")
        if auth.endswith("/identity"):
            self.env["OS_AUTH_URL"] = auth + "/v3"
        self.env.update(
            TF_DATA_DIR=str(self.root / ".data"), TF_IN_AUTOMATION="1", TF_INPUT="0"
        )
        self.env.pop("TF_LOG", None)
        self.env.pop("TF_LOG_PATH", None)
        # Caller-controlled CLI flags could redirect state or enable debug secrets.
        for key in list(self.env):
            if key.startswith("TF_CLI_ARGS"):
                self.env.pop(key)

    def run(self, *args: str) -> str:
        return command(
            [self.manifest.terraform.get("binary", "terraform"), *args],
            cwd=self.root,
            env=self.env,
            output_file=self.journal.root
            / "logs"
            / ("terraform-" + args[0] + "-" + str(time.time_ns()) + ".json"),
        )

    def prepare(self, inputs: dict[str, Any]) -> None:
        path = self.root / "inputs.tfvars.json"
        if path.exists():
            if read_json(path) != inputs:
                raise InfrastructureError("IMMUTABLE_TERRAFORM_INPUTS_CHANGED")
        else:
            module = self.manifest.repository / "infra/terraform/cloudcore"
            for source in [*module.glob("*.tf"), module / ".terraform.lock.hcl"]:
                if not source.is_file():
                    raise InfrastructureError("TERRAFORM_MODULE_INCOMPLETE")
                shutil.copyfile(source, self.root / source.name)
            write_private(path, inputs)
        self.run(
            "init",
            "-input=false",
            "-no-color",
            "-lockfile=readonly",
            "-backend-config=path=" + str(self.root / "terraform.tfstate"),
        )

    def state(self) -> dict[str, Any]:
        path = self.root / "terraform.tfstate"
        return read_json(path) if path.exists() else {"resources": []}

    def verify_state(self, expected_id: str | None = None) -> str | None:
        found = None
        for resource in self.state().get("resources", []):
            if resource.get("mode") != "managed":
                continue
            kind, name = resource["type"], resource["name"]
            if name not in (
                "candidate",
                "attempt",
                "egress_ipv4",
                "clone_dhcp",
                "ssh",
                "vpn_tcp",
                "vpn_udp",
                "xui",
            ):
                raise InfrastructureError("STATE_RESOURCE_NOT_ALLOWLISTED")
            for instance in resource.get("instances", []):
                attributes = instance["attributes"]
                if kind == "openstack_compute_instance_v2":
                    if (
                        name != "candidate"
                        or attributes.get("metadata", {}).get("rotation_attempt_id")
                        != self.journal.id
                    ):
                        raise InfrastructureError("STATE_OWNER_MISMATCH")
                    found = attributes["id"]
                    if expected_id and found != expected_id:
                        raise InfrastructureError("INSTANCE_ID_MISMATCH")
                elif kind not in {
                    "terraform_data",
                    "openstack_networking_port_v2",
                    "openstack_networking_secgroup_v2",
                    "openstack_networking_secgroup_rule_v2",
                }:
                    raise InfrastructureError("STATE_RESOURCE_NOT_ALLOWLISTED")
        return found

    def plan(self, *, destroy=False) -> dict[str, Any]:
        args = [
            "plan",
            "-input=false",
            "-no-color",
            "-lock-timeout=60s",
            "-var-file=inputs.tfvars.json",
            "-out=operation.plan",
        ]
        if destroy:
            args.append("-destroy")
        self.run(*args)
        plan = json.loads(self.run("show", "-json", "operation.plan"))
        for change in plan.get("resource_changes", []):
            actions = change["change"]["actions"]
            if not destroy and "delete" in actions:
                raise InfrastructureError("TERRAFORM_REPLACEMENT_FORBIDDEN")
            if destroy and actions not in (["delete"], ["no-op"], ["read"]):
                raise InfrastructureError("UNSAFE_DESTROY_PLAN")
        return plan

    def provision(self, inputs: dict[str, Any]) -> dict[str, str]:
        self.prepare(inputs)
        known = self.verify_state(self.journal.data.get("candidate", {}).get("id"))
        if self.journal.data.get("apply_intent") and not known:
            # A killed provider may have created a server before saving its ID.
            # Replaying create here can bill a second VPS. Retain for exact import.
            raise InfrastructureError("APPLY_OUTCOME_UNCERTAIN_RETAINED")
        plan = self.plan()
        if self.journal.data.get("apply_intent"):
            for change in plan.get("resource_changes", []):
                if (
                    change["address"] == self.SERVER
                    and "create" in change["change"]["actions"]
                ):
                    raise InfrastructureError("CANDIDATE_RECREATE_FORBIDDEN")
        self.journal.save(apply_intent=True)
        self.run(
            "apply", "-input=false", "-no-color", "-lock-timeout=60s", "operation.plan"
        )
        outputs = json.loads(self.run("output", "-json"))
        if outputs["attempt_id"]["value"] != self.journal.id:
            raise InfrastructureError("STATE_OWNER_MISMATCH")
        identity = outputs["instance_id"]["value"]
        if self.verify_state(identity) != identity:
            raise InfrastructureError("INSTANCE_ID_MISMATCH")
        address = str(ipaddress.IPv4Address(outputs["public_ipv4"]["value"]))
        return {"id": identity, "ip": address}

    def destroy(self, expected_id: str | None) -> None:
        inputs = self.root / "inputs.tfvars.json"
        if not inputs.exists():
            if self.journal.data.get("apply_intent") or expected_id:
                raise InfrastructureError("STATE_MISSING_RESOURCE_RETAINED")
            return
        self.prepare(read_json(inputs))
        identity = self.verify_state(expected_id)
        if (
            not identity
            and self.journal.data.get("apply_intent")
            and not self.journal.data.get("destroy_intent")
        ):
            raise InfrastructureError("APPLY_OUTCOME_UNCERTAIN_RETAINED")
        self.plan(destroy=True)
        self.journal.save(destroy_intent=True)
        self.run(
            "apply", "-input=false", "-no-color", "-lock-timeout=60s", "operation.plan"
        )
        if any(
            r.get("mode") == "managed" and r.get("instances")
            for r in self.state().get("resources", [])
        ):
            raise InfrastructureError("CLEANUP_RESOURCE_RETAINED")
        self.journal.save(destroyed=True)


class CloudflareDNS:
    """Compare, mutate with an operation marker, and verify authoritative API state.

    Cloudflare does not promise atomic conditional DNS writes. The PG node lock
    serializes our writers; a foreign concurrent writer is detected by readback.
    """

    def __init__(self, config: dict[str, Any], client: httpx.Client | None = None):
        self.config = config
        self.client = client or httpx.Client(
            base_url="https://api.cloudflare.com/client/v4",
            timeout=30,
            headers={
                "Authorization": "Bearer "
                + os.environ[config.get("token_env", "CLOUDFLARE_API_TOKEN")]
            },
        )
        self.records = "/zones/" + config["zone_id"] + "/dns_records"

    def request(self, method: str, path: str, **kwargs):
        try:
            response = self.client.request(method, path, **kwargs)
            data = response.json()
            if response.is_error or not data.get("success"):
                raise InfrastructureError("CLOUDFLARE_REQUEST_FAILED")
            return data["result"]
        except (httpx.HTTPError, ValueError, KeyError):
            raise InfrastructureError("CLOUDFLARE_REQUEST_FAILED") from None

    def verify_token(self) -> None:
        result = self.request(
            "GET", "/accounts/" + self.config["account_id"] + "/tokens/verify"
        )
        if result.get("status") != "active":
            raise InfrastructureError("CLOUDFLARE_TOKEN_INACTIVE")

    def lookup(self, name: str) -> dict[str, Any] | None:
        records = self.request(
            "GET", self.records, params={"name": name, "per_page": 100}
        )
        records = [
            record
            for record in records
            if record["name"].rstrip(".") == name.rstrip(".")
        ]
        if len(records) > 1:
            raise InfrastructureError("DNS_AMBIGUOUS_RECORD")
        return records[0] if records else None

    @staticmethod
    def matches(record, *, name, address, marker):
        return (
            record is not None
            and record.get("type") == "A"
            and record.get("name", "").rstrip(".") == name.rstrip(".")
            and record.get("content") == address
            and record.get("proxied") is False
            and record.get("comment", "") == marker
        )

    def set_a(self, name: str, address: str, marker: str, *, expected=None):
        address = str(ipaddress.IPv4Address(address))
        current = self.lookup(name)
        if self.matches(current, name=name, address=address, marker=marker):
            return current
        if expected is None:
            if current:
                raise InfrastructureError("DNS_OWNERSHIP_CONFLICT")
        elif not current or any(
            current.get(key) != expected.get(key)
            for key in (
                "id",
                "type",
                "name",
                "content",
                "proxied",
                "comment",
                "modified_on",
            )
        ):
            raise InfrastructureError("DNS_COMPARE_FAILED")
        payload = {
            "type": "A",
            "name": name,
            "content": address,
            "proxied": False,
            "ttl": 60,
            "comment": marker,
        }
        if current:
            self.request("PATCH", self.records + "/" + current["id"], json=payload)
        else:
            self.request("POST", self.records, json=payload)
        result = self.lookup(name)
        if not self.matches(result, name=name, address=address, marker=marker):
            raise InfrastructureError("DNS_READBACK_FAILED")
        return result

    def delete_owned(self, name: str, address: str, marker: str) -> None:
        record = self.lookup(name)
        if record is None:
            return
        if not self.matches(record, name=name, address=address, marker=marker):
            raise InfrastructureError("DNS_OWNERSHIP_CONFLICT")
        self.request("DELETE", self.records + "/" + record["id"])
        if self.lookup(name):
            raise InfrastructureError("DNS_DELETE_READBACK_FAILED")


class InfrastructureBackend:
    def __init__(self, manifest: RotationManifest, core_gate=None):
        self.manifest = manifest
        self.core_gate = core_gate

    def journal(self, operation_id) -> Journal:
        return Journal(self.manifest.state_root, str(operation_id))

    def dns(self) -> CloudflareDNS:
        return CloudflareDNS(self.manifest.cloudflare)

    def source(self, operation) -> dict[str, Any]:
        if operation.source_name not in self.manifest.sources or not re.fullmatch(
            r"[A-Za-z0-9_-]+", operation.source_name
        ):
            raise InfrastructureError("SOURCE_NOT_ALLOWLISTED")
        journal = self.journal(operation.id)
        source = journal.data.get("source")
        if source is None:
            source = self.manifest.sources.get(operation.source_name)
            registry = (
                self.manifest.state_root
                / "active-sources"
                / (operation.source_name + ".json")
            )
            if registry.exists():
                source = {**(source or {}), **read_json(registry)}
        if source is None or source["node_id"] != operation.target_node_id:
            raise InfrastructureError("SOURCE_IDENTITY_MISMATCH")
        if "source" not in journal.data:
            source = dict(source)
            source["disk_clone"] = bool(
                self.manifest.terraform.get("disk_clone", False)
            )
            if source["disk_clone"] and (
                source.get("provider") != "cloudcore"
                or source.get("retirement_mode") != "managed"
                or not source.get("server_id")
                or not source.get("previous_operation_id")
            ):
                raise InfrastructureError("CLONE_MANAGED_SOURCE_REQUIRED")
            journal.save(source=source)
        return source

    def clone_call(self, operation, journal, method, *args):
        from .rotation_clone import clone_call

        return clone_call(self, operation, journal, method, *args)

    def activate_source(self, operation, journal: Journal) -> None:
        source = self.source(operation)
        active = {
            **source,
            "ssh_host": operation.candidate_ip,
            "public_ip": operation.candidate_ip,
            "server_id": operation.candidate_id,
            "previous_operation_id": journal.id,
            "provider": "cloudcore",
            "retirement_mode": "managed",
            "node_container": source["candidate_node_container"],
            "ssh_port": 22,
        }
        write_private(
            self.manifest.state_root
            / "active-sources"
            / (operation.source_name + ".json"),
            active,
        )

    def restore_active_source(self, operation, journal: Journal) -> None:
        source = self.source(operation)
        registry = (
            self.manifest.state_root
            / "active-sources"
            / (operation.source_name + ".json")
        )
        if registry.exists():
            active = read_json(registry)
            if active != source and (
                active.get("previous_operation_id") != journal.id
                or active.get("server_id")
                != journal.data.get("candidate", {}).get("id")
            ):
                raise InfrastructureError("ACTIVE_SOURCE_CONFLICT")
        write_private(
            self.manifest.state_root
            / "active-sources"
            / (operation.source_name + ".json"),
            source,
        )

    def validate_rollback(self, operation, journal: Journal) -> None:
        source = self.source(operation)
        if source.get("retirement_mode") == "managed":
            previous = self.journal(source["previous_operation_id"])
            if previous.data.get("destroy_intent") or previous.data.get("destroyed"):
                raise InfrastructureError(
                    "SOURCE_RETIREMENT_STARTED_ROLLBACK_FORBIDDEN"
                )

    def preflight_source(self, operation, journal: Journal) -> None:
        import dns.exception
        import dns.resolver

        source = self.source(operation)
        aliases = source.get("public_aliases")
        if (
            not isinstance(aliases, list)
            or not aliases
            or not all(
                isinstance(alias, str)
                and re.fullmatch(r"[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*", alias)
                for alias in aliases
            )
        ):
            raise InfrastructureError("PUBLIC_ALIASES_REQUIRED")
        canonical = source["dns_name"].rstrip(".").lower()
        try:
            for alias in aliases:
                current = alias.rstrip(".").lower()
                seen = set()
                while current != canonical:
                    if current in seen or len(seen) >= 8:
                        raise InfrastructureError("PUBLIC_ALIAS_CNAME_MISMATCH")
                    seen.add(current)
                    answer = dns.resolver.resolve(current, "CNAME", lifetime=10)
                    targets = {str(item.target).rstrip(".").lower() for item in answer}
                    if len(targets) != 1:
                        raise InfrastructureError("PUBLIC_ALIAS_CNAME_MISMATCH")
                    current = targets.pop()
            addresses = {
                str(item.address)
                for item in dns.resolver.resolve(canonical, "A", lifetime=10)
            }
        except dns.exception.DNSException:
            raise InfrastructureError("PUBLIC_ALIAS_DNS_UNAVAILABLE") from None
        if addresses != {source["public_ip"]}:
            raise InfrastructureError("PUBLIC_DNS_SOURCE_MISMATCH")

    def network_pool(self) -> dict[str, dict]:
        if self.manifest.terraform.get("network_discovery", "all_public") == "static":
            return {
                name: {"network_name": name, "subnet_cidr": None, **mapping}
                for name, mapping in self.manifest.terraform["networks"].items()
            }
        from .rotation_networks import NetworkDiscoveryError, discover_networks

        try:
            return discover_networks()
        except NetworkDiscoveryError as error:
            raise InfrastructureError(str(error)) from None

    def network_inputs(self, operation, journal: Journal) -> dict[str, Any]:
        fields = ("network_id", "network_name", "subnet_id", "subnet_cidr")
        if "network_inputs" in journal.data:
            return journal.data["network_inputs"]
        # Older attempts already have immutable inputs. Discovery must never
        # retarget their port, even if the provider renamed or removed a network.
        saved = journal.root / "terraform/inputs.tfvars.json"
        if saved.exists():
            inputs = read_json(saved)
            mapping = {
                key: inputs[key]
                for key in fields
                if key != "subnet_cidr" or key in inputs
            }
            journal.save(network_inputs=mapping)
            return mapping
        selected = journal.data.get("network")
        legacy = self.manifest.terraform.get("networks", {})
        if selected and selected in legacy:
            mapping = {
                "network_name": selected,
                "subnet_cidr": None,
                **legacy[selected],
            }
        else:
            networks = self.network_pool()
            if selected and selected not in networks:
                raise InfrastructureError("SELECTED_NETWORK_UNAVAILABLE")
            selected = (
                next(
                    (
                        key
                        for key, value in networks.items()
                        if key not in operation.attempted_networks
                        and value.get("legacy_name") not in operation.attempted_networks
                    ),
                    None,
                )
                if not selected
                else selected
            )
            if selected is None:
                raise InfrastructureError("NETWORKS_EXHAUSTED")
            mapping = {key: networks[selected][key] for key in fields}
        journal.save(network=selected, network_inputs=mapping)
        return mapping

    def provision(self, operation, journal: Journal) -> dict[str, Any]:
        source = self.source(operation)
        if self.core_gate is None:
            raise InfrastructureError("TEST_CORE_GATE_REQUIRED")
        self.core_gate.prepare(operation, journal)
        saved_inputs = journal.root / "terraform/inputs.tfvars.json"
        if saved_inputs.exists():
            inputs = read_json(saved_inputs)
            legacy_core = inputs.get("core_ssh_ipv4")
            current_core = self.manifest.terraform["inputs"].get("core_ssh_ipv4")
            if (
                legacy_core != current_core
                or not legacy_core
                or inputs.get("ssh_allowed_cidrs") != [str(legacy_core) + "/32"]
            ) and not Terraform(self.manifest, journal).verify_state(
                journal.data.get("candidate", {}).get("id")
            ):
                raise InfrastructureError("LEGACY_SSH_ATTEMPT_REQUIRES_CLEANUP")
        else:
            inputs = dict(self.manifest.terraform["inputs"])
            try:
                core_ip = ipaddress.IPv4Address(inputs["core_ssh_ipv4"])
                if not core_ip.is_global:
                    raise ValueError
            except (KeyError, ValueError, TypeError):
                raise InfrastructureError("CORE_SSH_IPV4_REQUIRED") from None
            inputs["ssh_allowed_cidrs"] = [str(core_ip) + "/32"]
        if source.get("disk_clone"):
            inputs.update(self.clone_call(operation, journal, "image_inputs"))
        else:
            journal.once(
                "test_egress", lambda: self.capture_test_egress(operation, journal)
            )
        network = self.network_inputs(operation, journal)
        selected = journal.data["network"]
        inputs.update(network, attempt_id=journal.id)
        candidate = journal.once(
            "candidate", lambda: Terraform(self.manifest, journal).provision(inputs)
        )
        if source.get("disk_clone"):
            self.clone_call(operation, journal, "verify_candidate_state")
            self.clone_call(operation, journal, "test")
        if "test_hostname" not in journal.data:
            journal.save(
                test_hostname="test-"
                + secrets.token_hex(12)
                + "."
                + self.manifest.cloudflare["test_zone"]
            )
        dns = self.dns()
        dns.verify_token()
        journal.once(
            "test_dns",
            lambda: dns.set_a(
                journal.data["test_hostname"],
                candidate["ip"],
                "balagan-rotation:" + journal.id,
            ),
        )
        self.issue_test_certificate(journal)
        journal.once("ssh_ready", lambda: self.wait_for_ssh(operation, journal))
        journal.once(
            "bootstrap", lambda: self.playbook(operation, journal, "bootstrap")
        )
        receipt = read_json(journal.root / "artifacts" / journal.id / "bootstrap.json")
        url = receipt["test_subscription_url"]
        parsed = urlsplit(url)
        if (
            receipt.get("rotation_id") != journal.id
            or parsed.scheme != "https"
            or parsed.hostname != journal.data["test_hostname"]
            or not parsed.path.startswith("/sub/")
            or parsed.username
            or parsed.password
            or parsed.port not in (None, 443)
            or parsed.query
            or parsed.fragment
            or not parsed.path.removeprefix("/sub/")
        ):
            raise InfrastructureError("INVALID_TEST_SUBSCRIPTION_RECEIPT")
        self.check_subscription(url)
        try:
            probe = read_json(
                journal.root / "artifacts" / journal.id / "test-vpn-check.json"
            )
            verified = (
                probe.get("rotation_id") == journal.id
                and probe.get("egress_sha256") == journal.data["test_egress"]["sha256"]
                and {p.get("transport") for p in probe.get("passed", [])}
                == {"tcp", "xhttp"}
                and len(probe.get("passed", [])) == 2
                and all(
                    p.get("http_status") == 200
                    and p.get("exit_ip") != candidate["ip"]
                    and ipaddress.IPv4Address(p.get("exit_ip", "")).is_global
                    for p in probe.get("passed", [])
                )
            )
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            verified = False
        if not verified:
            raise InfrastructureError("TEST_HELSINKI_NOT_VERIFIED")
        self.core_gate.wait(operation, journal)
        return {
            **candidate,
            "hostname": journal.data["test_hostname"],
            "url": url,
            "network": selected,
        }

    def capture_test_egress(
        self, operation, journal: Journal, *, target_host=None
    ) -> dict[str, str]:
        import base64
        import hashlib

        source = self.source(operation)
        balancer = self.manifest.ansible["vars"]["rotation_test"].get(
            "egress_balancer_tag"
        )
        if not isinstance(balancer, str) or not balancer:
            raise InfrastructureError("TEST_EGRESS_BALANCER_REQUIRED")
        script = self.manifest.repository / "nodes/ansible/rotation/scripts/egress.py"
        program = base64.b64encode(script.read_bytes()).decode()
        result = command(
            [
                "ssh",
                *self.ssh_options(source, journal),
                "-p",
                str(22 if target_host else source.get("ssh_port", 22)),
                "root@" + (target_host or source["ssh_host"]),
                "python3 -c \"import base64;exec(base64.b64decode('"
                + program
                + "'))\"",
            ],
            cwd=journal.root,
            timeout=60,
            stdin=json.dumps(
                {"database": "/etc/x-ui/x-ui.db", "balancer_tag": balancer}
            ),
            output_file=journal.root / "logs" / "egress-export.json",
        )
        try:
            exported = json.loads(result)
            if exported["schema_version"] != 1 or exported["balancer_tag"] != balancer:
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise InfrastructureError("TEST_EGRESS_EXPORT_INVALID") from None
        path = journal.root / "test-egress.json"
        write_private(path, exported)
        return {
            "file": str(path),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }

    def issue_test_certificate(self, journal: Journal) -> dict[str, str]:
        """DNS-01 issuance is resumable using a private per-attempt lineage."""
        root = private_directory(journal.root / "acme")
        hostname = journal.data["test_hostname"]
        certificate = root / "config/live" / hostname / "fullchain.pem"
        key = certificate.with_name("privkey.pem")
        credentials = root / "cloudflare.ini"
        email = self.manifest.acme.get("email")
        if not email:
            raise InfrastructureError("ACME_EMAIL_REQUIRED")
        token = os.environ[
            self.manifest.cloudflare.get("token_env", "CLOUDFLARE_API_TOKEN")
        ]
        if not token or "\n" in token or "\r" in token:
            raise InfrastructureError("INVALID_DNS_TOKEN")
        if credentials.is_symlink():
            raise InfrastructureError("UNSAFE_STATE_PATH")
        try:
            descriptor = os.open(
                credentials, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600
            )
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                stream.write("dns_cloudflare_api_token = " + token + "\n")
            credentials.chmod(0o600)
            command(
                [
                    "certbot",
                    "certonly",
                    "--non-interactive",
                    "--agree-tos",
                    "--email",
                    email,
                    "--dns-cloudflare",
                    "--dns-cloudflare-credentials",
                    str(credentials),
                    "--dns-cloudflare-propagation-seconds",
                    str(self.manifest.acme.get("propagation_seconds", 60)),
                    "--config-dir",
                    str(root / "config"),
                    "--work-dir",
                    str(root / "work"),
                    "--logs-dir",
                    str(root / "logs"),
                    "--cert-name",
                    hostname,
                    "--keep-until-expiring",
                    "-d",
                    hostname,
                ],
                cwd=journal.root,
            )
        finally:
            credentials.unlink(missing_ok=True)
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization

        try:
            cert = x509.load_pem_x509_certificate(certificate.read_bytes())
            private_key = serialization.load_pem_private_key(
                key.read_bytes(), password=None
            )
            names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName)
            if (
                hostname not in names.value.get_values_for_type(x509.DNSName)
                or cert.not_valid_after_utc <= datetime.now(UTC) + timedelta(hours=1)
                or cert.not_valid_before_utc > datetime.now(UTC)
                or cert.public_key().public_bytes(
                    serialization.Encoding.DER,
                    serialization.PublicFormat.SubjectPublicKeyInfo,
                )
                != private_key.public_key().public_bytes(
                    serialization.Encoding.DER,
                    serialization.PublicFormat.SubjectPublicKeyInfo,
                )
            ):
                raise ValueError("certificate mismatch")
        except (OSError, ValueError, x509.ExtensionNotFound):
            raise InfrastructureError("INVALID_TEST_CERTIFICATE") from None
        result = {"certificate": str(certificate), "private_key": str(key)}
        journal.save(test_tls=result)
        return result

    def wait_for_ssh(self, operation, journal: Journal) -> bool:
        source = self.source(operation)
        deadline = time.monotonic() + 300
        for attempt in range(60):
            try:
                command(
                    [
                        "ssh",
                        *self.ssh_options(source, journal),
                        "-p",
                        "22",
                        "root@" + journal.data["candidate"]["ip"],
                        "true",
                    ],
                    cwd=journal.root,
                    timeout=25,
                )
                return True
            except InfrastructureError:
                if attempt == 59 or time.monotonic() >= deadline:
                    raise InfrastructureError("CANDIDATE_SSH_NOT_READY") from None
                time.sleep(3)

    def check_subscription(self, url: str) -> None:
        import base64
        import binascii

        with httpx.Client(
            timeout=15, follow_redirects=False, trust_env=False
        ) as client:
            for attempt in range(20):
                try:
                    response = client.get(url)
                    response.raise_for_status()
                    links = (
                        base64.b64decode(response.content.strip(), validate=True)
                        .decode()
                        .splitlines()
                    )
                    if (
                        len(links) != 2
                        or len(set(links)) != 2
                        or any(
                            urlsplit(link).scheme != "vless"
                            or not urlsplit(link).hostname
                            for link in links
                        )
                    ):
                        raise ValueError("invalid bundle")
                    return
                except (httpx.HTTPError, ValueError, binascii.Error):
                    if attempt == 19:
                        raise InfrastructureError(
                            "TEST_SUBSCRIPTION_NOT_READY"
                        ) from None
                    time.sleep(3)

    def playbook(self, operation, journal: Journal, name: str) -> bool:
        if name not in {
            "bootstrap",
            "capture",
            "promote",
            "verify-public",
            "cleanup-test",
        }:
            raise InfrastructureError("PLAYBOOK_NOT_ALLOWLISTED")
        source = self.source(operation)
        candidate = journal.data["candidate"]
        clone_capture = source.get("disk_clone") and name == "capture"
        if clone_capture:
            self.clone_call(operation, journal, "final_disk")
        if source.get("disk_clone") and name == "promote":
            self.clone_call(operation, journal, "release")
        if candidate["ip"] == source["ssh_host"]:
            raise InfrastructureError("CANDIDATE_EQUALS_SOURCE")
        inventory = {
            "all": {
                "children": {
                    "rotation_source": {
                        "hosts": {
                            "source": {
                                "ansible_host": candidate["ip"]
                                if clone_capture
                                else source["ssh_host"],
                                "ansible_user": "root",
                                "ansible_port": 22
                                if clone_capture
                                else source.get("ssh_port", 22),
                            }
                        }
                    },
                    "rotation_candidate": {
                        "hosts": {
                            "candidate": {
                                "ansible_host": candidate["ip"],
                                "ansible_user": "root",
                                "ansible_port": 22,
                            }
                        }
                    },
                }
            }
        }
        write_private(journal.root / "inventory.json", inventory)
        variables = dict(self.manifest.ansible["vars"])
        variables.update(
            rotation_id=journal.id,
            rotation_candidate_address=candidate["ip"],
            rotation_artifact_dir=str(journal.root / "artifacts"),
            rotation_source_node_container=source["node_container"],
            rotation_capture_require_stopped=True,
            rotation_isolated_rehearsal=False,
            rotation_disk_clone=bool(source.get("disk_clone")),
            rotation_capture_from_clone=bool(clone_capture),
        )
        variables["rotation_test"] = {
            **variables["rotation_test"],
            "hostname": journal.data["test_hostname"],
            **journal.data.get("test_tls", {}),
            "egress_file": journal.data["test_egress"]["file"],
            "egress_sha256": journal.data["test_egress"]["sha256"],
            "candidate_ip": candidate["ip"],
        }
        if name == "bootstrap":
            if self.core_gate is None:
                raise InfrastructureError("TEST_CORE_GATE_REQUIRED")
            variables["rotation_test"]["enrollment_token"] = self.core_gate.prepare(
                operation, journal
            )
        variables["rotation_capture_ssh_args"] = self.ssh_options(source, journal)
        write_private(journal.root / "vars.json", variables)
        env = dict(
            os.environ,
            ANSIBLE_HOST_KEY_CHECKING="True",
            ANSIBLE_DISPLAY_ARGS_TO_STDOUT="False",
            ANSIBLE_LOG_PATH=os.devnull,
        )
        options = self.ssh_options(source, journal)
        import shlex

        env["ANSIBLE_SSH_COMMON_ARGS"] = shlex.join(options)
        command(
            [
                "ansible-playbook",
                "-i",
                str(journal.root / "inventory.json"),
                str(
                    self.manifest.repository
                    / "nodes/ansible/rotation"
                    / (name + ".yml")
                ),
                "-e",
                "@" + str(journal.root / "vars.json"),
            ],
            cwd=self.manifest.repository,
            env=env,
            output_file=journal.root / "logs" / (name + ".json"),
        )
        return True

    def ssh_options(self, source: dict[str, Any], journal: Journal) -> list[str]:
        return [
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            "UserKnownHostsFile=" + str(journal.root / "known_hosts"),
            "-o",
            "ConnectTimeout=20",
            "-i",
            str(self.manifest.ansible["ssh_private_key"]),
        ]

    def ssh_action(self, operation, journal: Journal, action: str) -> bool:
        source = self.source(operation)
        allowed = {"freeze", "drain", "restore_source", "stop_candidate"}
        if action not in allowed or not operation.approved_by:
            raise InfrastructureError("APPROVAL_REQUIRED")
        if source.get("disk_clone"):
            return self.clone_call(operation, journal, "action", action)
        host = (
            journal.data["candidate"]["ip"]
            if action == "stop_candidate"
            else source["ssh_host"]
        )
        payload = {
            "action": action,
            "node_container": source["node_container"],
            "candidate_container": source["candidate_node_container"],
            "candidate_ip": journal.data["candidate"]["ip"],
            "panel_port": source.get("panel_port", 2053),
            "id": journal.id,
        }
        # The remote program is shipped with the image, never supplied via the API.
        script = self.manifest.repository / "infra/node-rotation-worker/host_action.py"
        import base64

        program = base64.b64encode(script.read_bytes()).decode()
        remote = (
            "python3 -c \"import base64;exec(base64.b64decode('" + program + "'))\""
        )
        command(
            [
                "ssh",
                *self.ssh_options(source, journal),
                "-p",
                str(22 if action == "stop_candidate" else source.get("ssh_port", 22)),
                "root@" + host,
                remote,
            ],
            cwd=journal.root,
            stdin=json.dumps(payload),
            timeout=120,
            output_file=journal.root / "logs" / ("host-" + action + ".json"),
        )
        return True

    def cleanup_test(self, operation, journal: Journal) -> None:
        if self.core_gate is None:
            raise InfrastructureError("TEST_CORE_GATE_REQUIRED")
        self.core_gate.cleanup(operation, journal)
        if "bootstrap" in journal.data:
            journal.once(
                "test_removed",
                lambda: self.playbook(operation, journal, "cleanup-test"),
            )
        if "test_hostname" in journal.data and "candidate" in journal.data:
            self.dns().delete_owned(
                journal.data["test_hostname"],
                journal.data["candidate"]["ip"],
                "balagan-rotation:" + journal.id,
            )
        self.scrub_test_secrets(journal)

    def scrub_test_secrets(self, journal: Journal) -> None:
        for path in (
            journal.root / "artifacts" / journal.id / "bootstrap.json",
            journal.root / "vars.json",
            journal.root / "test-egress.json",
        ):
            if path.is_symlink() or not path.resolve().is_relative_to(
                journal.root.resolve()
            ):
                raise InfrastructureError("UNSAFE_STATE_PATH")
            path.unlink(missing_ok=True)
        acme = journal.root / "acme"
        if acme.is_symlink() or not acme.resolve().is_relative_to(
            journal.root.resolve()
        ):
            raise InfrastructureError("UNSAFE_STATE_PATH")
        if acme.exists():
            shutil.rmtree(acme)
        journal.save(test_secrets_removed=True)

    def cleanup_candidate(self, operation, journal: Journal) -> None:
        if self.core_gate is None:
            raise InfrastructureError("TEST_CORE_GATE_REQUIRED")
        self.core_gate.cleanup(operation, journal)
        if journal.data.get("dns_switch_intent"):
            source = self.source(operation)
            current = self.dns().lookup(source["dns_name"])
            baseline = journal.data.get("production_dns_before")
            if (
                not current
                or not baseline
                or any(
                    (current.get(key) or "") != (baseline.get(key) or "")
                    for key in ("type", "name", "content", "proxied", "comment")
                )
            ):
                raise InfrastructureError("DNS_ROLLBACK_REQUIRED_RESOURCE_RETAINED")
        if journal.data.get("freeze_intent") and not journal.data.get(
            "source_restored"
        ):
            journal.once(
                "candidate_stopped",
                lambda: self.ssh_action(operation, journal, "stop_candidate"),
            )
            journal.once(
                "source_restored",
                lambda: self.ssh_action(operation, journal, "restore_source"),
            )
        Terraform(self.manifest, journal).destroy(operation.candidate_id)
        if self.source(operation).get("disk_clone"):
            self.clone_call(operation, journal, "cleanup_images")
        self.restore_active_source(operation, journal)
        if "test_hostname" in journal.data and "candidate" in journal.data:
            self.dns().delete_owned(
                journal.data["test_hostname"],
                journal.data["candidate"]["ip"],
                "balagan-rotation:" + journal.id,
            )
        self.scrub_test_secrets(journal)

    def retire(self, operation, journal: Journal) -> None:
        source = self.source(operation)
        if source.get("retirement_mode", "manual") != "managed":
            return
        previous = self.journal(source["previous_operation_id"])
        active = read_json(
            self.manifest.state_root
            / "active-sources"
            / (operation.source_name + ".json")
        )
        if (
            previous.id == journal.id
            or source["server_id"] == journal.data["candidate"]["id"]
            or previous.data.get("candidate", {}).get("id") != source["server_id"]
            or previous.data.get("candidate", {}).get("ip") != source["public_ip"]
            or active.get("previous_operation_id") != journal.id
            or active.get("server_id") != journal.data["candidate"]["id"]
        ):
            raise InfrastructureError("UNSAFE_RETIREMENT_TARGET")
        Terraform(self.manifest, previous).destroy(source["server_id"])
        if source.get("disk_clone"):
            self.clone_call(operation, journal, "cleanup_images")
