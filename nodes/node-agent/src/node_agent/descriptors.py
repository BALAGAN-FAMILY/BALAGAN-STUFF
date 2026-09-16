from __future__ import annotations

import json
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml
from jsonschema import Draft202012Validator, FormatChecker


class DescriptorError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class InboundDescriptor:
    descriptor_version: str
    instance_id: str
    inbound_type: str
    profile: str
    adapter: str
    config_schema: str
    capabilities: tuple[str, ...]
    name: str | None = None
    base_url: str | None = None
    token_file: Path | None = None
    socket_path: Path | None = None
    service_name: str | None = None


class DescriptorLoader:
    def __init__(self, schema: dict[str, Any] | None = None) -> None:
        if schema is None:
            resource = files("node_agent.schemas").joinpath(
                "inbound-descriptor.schema.json"
            )
            schema = json.loads(resource.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        self._validator = Draft202012Validator(schema, format_checker=FormatChecker())

    def load(self, path: Path) -> InboundDescriptor:
        if path.is_symlink():
            raise DescriptorError(f"descriptor must not be a symlink: {path}")
        if not path.is_file():
            raise DescriptorError(f"descriptor is not a regular file: {path}")
        try:
            if path.suffix == ".json":
                document = json.loads(path.read_text(encoding="utf-8"))
            else:
                document = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, yaml.YAMLError) as exc:
            raise DescriptorError(f"cannot parse descriptor {path}: {exc}") from exc
        errors = sorted(
            self._validator.iter_errors(document), key=lambda error: list(error.path)
        )
        if errors:
            joined = "; ".join(error.message for error in errors)
            raise DescriptorError(f"invalid descriptor {path}: {joined}")

        base_url = document.get("base_url")
        if base_url is not None:
            parsed = urlparse(base_url)
            if parsed.scheme != "http" or parsed.hostname not in {
                "127.0.0.1",
                "::1",
                "localhost",
            }:
                raise DescriptorError("legacy adapter base_url must be loopback HTTP")
            try:
                port = parsed.port
            except ValueError as exc:
                raise DescriptorError(
                    "legacy adapter base_url has an invalid port"
                ) from exc
            if port is None or not 1 <= port <= 65535:
                raise DescriptorError(
                    "legacy adapter base_url port must be in 1..65535"
                )

        return InboundDescriptor(
            descriptor_version=document["descriptor_version"],
            instance_id=document["instance_id"],
            name=document.get("name"),
            inbound_type=document["inbound_type"],
            profile=document["profile"],
            adapter=document["adapter"],
            config_schema=document["config_schema"],
            capabilities=tuple(document["capabilities"]),
            base_url=base_url,
            token_file=Path(document["token_file"])
            if document.get("token_file")
            else None,
            socket_path=Path(document["socket_path"])
            if document.get("socket_path")
            else None,
            service_name=document.get("service_name"),
        )

    def discover(self, directory: Path) -> list[InboundDescriptor]:
        descriptors: list[InboundDescriptor] = []
        seen: set[str] = set()
        for pattern in ("*.yml", "*.yaml", "*.json"):
            for path in sorted(directory.glob(pattern)):
                descriptor = self.load(path)
                if descriptor.instance_id in seen:
                    raise DescriptorError(
                        f"duplicate inbound instance_id: {descriptor.instance_id}"
                    )
                seen.add(descriptor.instance_id)
                descriptors.append(descriptor)
        return sorted(descriptors, key=lambda descriptor: descriptor.instance_id)
