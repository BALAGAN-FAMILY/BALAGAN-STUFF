"""Scoped Nova/Glance/Neutron actions used only by the privileged worker."""

from __future__ import annotations

import ipaddress
import logging
import os
import ssl
import time
from uuid import UUID

import httpx

from .rotation_infra import InfrastructureError
from .rotation_networks import _authentication, _https


class CloudImages:
    def __init__(self, client=None, env=None):
        self.env = os.environ if env is None else env
        self.client = client or httpx.Client(
            timeout=30,
            trust_env=False,
            follow_redirects=False,
            verify=ssl.create_default_context(cafile=self.env.get("OS_CACERT") or None),
        )
        self.owned_client = client is None
        self.headers = {}
        self.endpoints = {}
        self.project = None

    def close(self):
        if self.owned_client:
            self.client.close()

    def authenticate(self):
        try:
            url = _https(self.env["OS_AUTH_URL"])
            if not url.endswith("/v3"):
                url += "/v3"
            for attempt in range(4):
                try:
                    r = self.client.post(
                        url + "/auth/tokens", json=_authentication(self.env)
                    )
                    if r.status_code in {429, 500, 502, 503, 504} and attempt < 3:
                        time.sleep(2**attempt)
                        continue
                    r.raise_for_status()
                    break
                except httpx.TransportError:
                    if attempt == 3:
                        raise
                    time.sleep(2**attempt)
            r.raise_for_status()
            data = r.json()["token"]
            self.project = data["project"]["id"]
            self.headers = {"X-Auth-Token": r.headers["X-Subject-Token"]}
            for service in ("compute", "image", "network"):
                urls = {
                    _https(e["url"])
                    for s in data["catalog"]
                    if s["type"] == service
                    for e in s["endpoints"]
                    if e["interface"] == "public"
                    and self.env["OS_REGION_NAME"]
                    in {e.get("region"), e.get("region_id")}
                }
                if len(urls) != 1:
                    raise ValueError("ambiguous endpoint")
                self.endpoints[service] = urls.pop()
            if not self.endpoints["image"].endswith("/v2"):
                self.endpoints["image"] += "/v2"
            if not self.endpoints["network"].endswith("/v2.0"):
                self.endpoints["network"] += "/v2.0"
        except (httpx.HTTPError, KeyError, ValueError, TypeError):
            raise InfrastructureError("CLONE_AUTH_FAILED") from None

    def request(self, service, method, path, *, missing=False, **kwargs):
        if not self.headers:
            self.authenticate()
        refreshed = False
        for attempt in range(4):
            try:
                r = self.client.request(
                    method,
                    self.endpoints[service] + path,
                    headers=self.headers,
                    **kwargs,
                )
                if r.status_code == 401 and not refreshed:
                    # An explicit auth rejection has no side effect, including
                    # for POST. Snapshot polling may outlive a Keystone token.
                    self.authenticate()
                    refreshed = True
                    continue
                if missing and r.status_code == 404:
                    return None
                if r.is_error:
                    logging.getLogger(__name__).warning(
                        "clone API service=%s method=%s status=%s",
                        service,
                        method,
                        r.status_code,
                    )
                if (
                    method == "GET"
                    and r.status_code in {429, 500, 502, 503, 504}
                    and attempt < 3
                ):
                    time.sleep(2**attempt)
                    continue
                r.raise_for_status()
                return r.json() if r.content else {}
            except httpx.HTTPStatusError:
                break
            except (httpx.HTTPError, ValueError):
                if method == "GET" and attempt < 3:
                    time.sleep(2**attempt)
                    continue
                break
        # Never repeat a POST after transport errors or an ambiguous 5xx reply.
        # No response body or URL: they may carry credentials/private metadata.
        raise InfrastructureError("CLONE_" + service.upper() + "_REQUEST_FAILED")

    def server(self, identifier):
        identifier = str(UUID(identifier))
        s = self.request("compute", "GET", "/servers/" + identifier)["server"]
        if s["id"] != identifier or s.get("tenant_id") != self.project:
            raise InfrastructureError("CLONE_SERVER_OWNER_MISMATCH")
        return s

    def source(self, source, previous):
        if (
            source.get("provider") != "cloudcore"
            or previous.data.get("candidate", {}).get("id") != source.get("server_id")
            or previous.data.get("candidate", {}).get("ip") != source.get("public_ip")
        ):
            raise InfrastructureError("CLONE_SOURCE_NOT_OWNED")
        s = self.server(source["server_id"])
        if (
            s.get("metadata", {}).get("rotation_attempt_id") != previous.id
            or s.get("os-extended-volumes:volumes_attached") != []
            or not s.get("image", {}).get("id")
        ):
            raise InfrastructureError("CLONE_LOCAL_ROOT_ONLY")
        addresses = {
            a["addr"] for group in s.get("addresses", {}).values() for a in group
        }
        if source["public_ip"] not in addresses:
            raise InfrastructureError("CLONE_SOURCE_ADDRESS_MISMATCH")
        flavor = self.flavor(s)
        if flavor.get("OS-FLV-EXT-DATA:ephemeral", 0) or flavor.get("swap"):
            raise InfrastructureError("CLONE_ADDITIONAL_LOCAL_DISK_UNSUPPORTED")
        return s

    def flavor(self, server):
        return self.request(
            "compute", "GET", "/flavors/" + str(UUID(server["flavor"]["id"]))
        )["flavor"]

    def candidate(self, journal):
        c = journal.data["candidate"]
        s = self.server(c["id"])
        addresses = {
            a["addr"] for group in s.get("addresses", {}).values() for a in group
        }
        if (
            s.get("metadata", {}).get("rotation_attempt_id") != journal.id
            or c["ip"] not in addresses
        ):
            raise InfrastructureError("CLONE_CANDIDATE_OWNER_MISMATCH")
        return s

    def wait_server(self, identifier, status, *, image=None, timeout=1200):
        deadline = time.monotonic() + timeout
        while True:
            s = self.server(identifier)
            if (
                s["status"] == status
                and not s.get("OS-EXT-STS:task_state")
                and (image is None or s.get("image", {}).get("id") == image)
            ):
                return s
            if s["status"] == "ERROR" or time.monotonic() >= deadline:
                raise InfrastructureError("CLONE_SERVER_NOT_READY")
            time.sleep(3)

    def power(self, identifier, status):
        s = self.server(identifier)
        deadline = time.monotonic() + 1200
        while s.get("OS-EXT-STS:task_state"):
            if time.monotonic() >= deadline:
                raise InfrastructureError("CLONE_POWER_TRANSITION_TIMEOUT")
            time.sleep(3)
            s = self.server(identifier)
        if s["status"] != status:
            if s["status"] not in {"ACTIVE", "SHUTOFF"}:
                raise InfrastructureError("CLONE_POWER_STATE_UNSAFE")
            self.request(
                "compute",
                "POST",
                "/servers/" + identifier + "/action",
                json={"os-stop" if status == "SHUTOFF" else "os-start": None},
            )
        return self.wait_server(identifier, status)

    def image(self, identifier, journal, phase, source_id, *, missing=False):
        image = self.request(
            "image", "GET", "/images/" + str(UUID(identifier)), missing=missing
        )
        if image is None:
            return None
        if (
            image.get("owner") != self.project
            or image.get("visibility") != "private"
            or image.get("balagan_rotation") != journal.id
            or image.get("balagan_phase") != phase
            or image.get("balagan_source") != source_id
        ):
            raise InfrastructureError("CLONE_IMAGE_OWNER_MISMATCH")
        return image

    def snapshot(self, journal, source, previous, phase):
        self.source(source, previous)
        identifier = source["server_id"]
        key = phase + "_image"
        if key in journal.data:
            self.image(journal.data[key], journal, phase, identifier)
            return journal.data[key]
        # Record restart responsibility before the source can be stopped.
        journal.save(**{phase + "_stop_intent": True})
        self.power(identifier, "SHUTOFF")
        intent = phase + "_snapshot_intent"
        name = "balagan-" + journal.id + "-" + phase
        if not journal.data.get(intent):
            journal.save(**{intent: True})
            self.request(
                "compute",
                "POST",
                "/servers/" + identifier + "/action",
                json={
                    "createImage": {
                        "name": name,
                        "metadata": {
                            "balagan_rotation": journal.id,
                            "balagan_phase": phase,
                            "balagan_source": identifier,
                        },
                    }
                },
            )
        deadline = time.monotonic() + 1200
        while True:
            # Never follow a pagination URL carrying the token to another host.
            images = self.request("image", "GET", "/images", params={"name": name})[
                "images"
            ]
            if len(images) > 1:
                raise InfrastructureError("CLONE_IMAGE_AMBIGUOUS")
            if images:
                image = self.image(images[0]["id"], journal, phase, identifier)
                if image["status"] == "active":
                    journal.save(**{key: image["id"]})
                    return image["id"]
                if image["status"] in {"killed", "deleted", "pending_delete"}:
                    raise InfrastructureError("CLONE_SNAPSHOT_FAILED")
            if time.monotonic() >= deadline:
                raise InfrastructureError("CLONE_SNAPSHOT_OUTCOME_UNCERTAIN")
            time.sleep(3)

    def security_group(self, journal):
        self.candidate(journal)
        ports = self.request(
            "network",
            "GET",
            "/ports",
            params={"device_id": journal.data["candidate"]["id"]},
        )["ports"]
        if len(ports) != 1 or len(ports[0].get("security_groups", [])) != 1:
            raise InfrastructureError("CLONE_PORT_AMBIGUOUS")
        port = ports[0]
        if (
            not port.get("port_security_enabled")
            or port.get("project_id", port.get("tenant_id")) != self.project
        ):
            raise InfrastructureError("CLONE_PORT_UNSAFE")
        sg = self.request(
            "network", "GET", "/security-groups/" + port["security_groups"][0]
        )["security_group"]
        if (
            sg["name"] != "neth1-" + journal.id + "-sg"
            or sg.get("project_id", sg.get("tenant_id")) != self.project
        ):
            raise InfrastructureError("CLONE_SECURITY_GROUP_NOT_OWNED")
        if sg.get("stateful", True) is not True:
            raise InfrastructureError("CLONE_STATEFUL_SECURITY_GROUP_REQUIRED")
        ipv4 = [
            x
            for x in port.get("fixed_ips", [])
            if ipaddress.ip_address(x["ip_address"]).version == 4
        ]
        if len(ipv4) != 1 or ipv4[0]["ip_address"] != journal.data["candidate"]["ip"]:
            raise InfrastructureError("CLONE_PORT_ADDRESS_MISMATCH")
        subnet = self.request(
            "network", "GET", "/subnets/" + str(UUID(ipv4[0]["subnet_id"]))
        )["subnet"]
        if (
            subnet["network_id"] != port["network_id"]
            or subnet["ip_version"] != 4
            or ipaddress.ip_address(ipv4[0]["ip_address"])
            not in ipaddress.ip_network(subnet["cidr"])
        ):
            raise InfrastructureError("CLONE_DHCP_SUBNET_MISMATCH")
        sg["clone_subnet_cidr"] = subnet["cidr"]
        return sg

    def quarantine(self, journal, core_ip):
        sg = self.security_group(journal)
        # DHCP is required even before the first SSH. Core WSS and every other
        # outbound flow remain denied, including IPv6.
        desired = [
            {
                "direction": direction,
                "ethertype": "IPv4",
                "protocol": protocol,
                "port_range_min": port,
                "port_range_max": port,
                "remote_ip_prefix": cidr,
            }
            for direction, protocol, port, cidr in [
                ("ingress", "tcp", 22, core_ip + "/32"),
                ("egress", "udp", 67, "255.255.255.255/32"),
                ("egress", "udp", 67, sg["clone_subnet_cidr"]),
                ("ingress", "udp", 68, sg["clone_subnet_cidr"]),
            ]
        ]

        def matches(rule, target):
            return all(rule.get(k) == v for k, v in target.items())

        for target in desired:
            if not any(matches(rule, target) for rule in sg["security_group_rules"]):
                self.request(
                    "network",
                    "POST",
                    "/security-group-rules",
                    json={
                        "security_group_rule": {
                            **target,
                            "security_group_id": sg["id"],
                            "description": "balagan clone isolation " + journal.id,
                        }
                    },
                )
        for r in sg["security_group_rules"]:
            keep = any(matches(r, target) for target in desired)
            if not keep:
                self.request(
                    "network",
                    "DELETE",
                    "/security-group-rules/" + r["id"],
                    missing=True,
                )
        actual = self.security_group(journal)["security_group_rules"]
        if len(actual) != len(desired) or not all(
            any(matches(rule, target) for rule in actual) for target in desired
        ):
            raise InfrastructureError("CLONE_QUARANTINE_NOT_VERIFIED")

    def release(self, journal, inputs):
        sg = self.security_group(journal)
        wanted = [
            ("egress", None, None, "0.0.0.0/0"),
            ("ingress", "tcp", 80, "0.0.0.0/0"),
            ("ingress", "tcp", 443, "0.0.0.0/0"),
            ("ingress", "udp", 443, "0.0.0.0/0"),
        ]
        if inputs.get("xui_panel_port"):
            wanted += [
                ("ingress", "tcp", inputs["xui_panel_port"], cidr)
                for cidr in inputs.get("xui_allowed_cidrs", [])
            ]
        for direction, protocol, port, cidr in wanted:
            if any(
                r["direction"] == direction
                and r.get("protocol") == protocol
                and r.get("port_range_min") == port
                and r.get("port_range_max") == port
                and r.get("remote_ip_prefix") == cidr
                for r in sg["security_group_rules"]
            ):
                continue
            rule = {
                "security_group_id": sg["id"],
                "direction": direction,
                "ethertype": "IPv4",
                "remote_ip_prefix": cidr,
                "description": "balagan clone " + journal.id,
            }
            if protocol:
                rule.update(protocol=protocol, port_range_min=port, port_range_max=port)
            self.request(
                "network",
                "POST",
                "/security-group-rules",
                json={"security_group_rule": rule},
            )

    def rebuild(self, journal, image_id):
        s = self.candidate(journal)
        image = self.image(
            image_id, journal, "final", journal.data["source"]["server_id"]
        )
        flavor = self.flavor(s)
        if (
            image.get("min_disk", 0) > flavor["disk"]
            or image.get("min_ram", 0) > flavor["ram"]
        ):
            raise InfrastructureError("CLONE_FLAVOR_TOO_SMALL")
        if not journal.data.get("rebuild_intent"):
            journal.save(rebuild_intent=True)
            self.request(
                "compute",
                "POST",
                "/servers/" + s["id"] + "/action",
                json={"rebuild": {"imageRef": image_id}},
            )
        # An ambiguous POST is not replayed: the exact requested disk must appear.
        self.wait_server(s["id"], "ACTIVE", image=image_id)
        self.candidate(journal)

    def delete_images(self, journal, source):
        for phase in ("test", "final"):
            identifier = journal.data.get(phase + "_image")
            if not identifier and journal.data.get(phase + "_snapshot_intent"):
                images = self.request(
                    "image",
                    "GET",
                    "/images",
                    params={"name": "balagan-" + journal.id + "-" + phase},
                )["images"]
                if len(images) != 1:
                    raise InfrastructureError("CLONE_SNAPSHOT_OUTCOME_UNCERTAIN")
                identifier = images[0]["id"]
                self.image(identifier, journal, phase, source["server_id"])
                journal.save(**{phase + "_image": identifier})
            if identifier and self.image(
                identifier, journal, phase, source["server_id"], missing=True
            ):
                self.request("image", "DELETE", "/images/" + identifier, missing=True)
                deadline = time.monotonic() + 120
                while self.image(
                    identifier, journal, phase, source["server_id"], missing=True
                ):
                    if time.monotonic() >= deadline:
                        raise InfrastructureError("CLONE_IMAGE_CLEANUP_PENDING")
                    time.sleep(3)
