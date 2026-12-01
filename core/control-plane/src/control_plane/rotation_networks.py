"""Read-only OpenStack inventory for the privileged rotation worker."""

from __future__ import annotations

import ipaddress
import os
from collections import Counter
from collections.abc import Mapping
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import httpx


class NetworkDiscoveryError(RuntimeError):
    pass


def _required(env: Mapping[str, str], key: str) -> str:
    value = env.get(key)
    if not value:
        raise NetworkDiscoveryError("OPENSTACK_DISCOVERY_AUTH_REQUIRED")
    return value


def _identity(env: Mapping[str, str], prefix: str) -> dict:
    if env.get(prefix + "_ID"):
        return {"id": env[prefix + "_ID"]}
    return {"name": _required(env, prefix + "_NAME")}


def _user(env: Mapping[str, str]) -> dict:
    if env.get("OS_USER_ID"):
        return {"id": env["OS_USER_ID"]}
    return {
        "name": _required(env, "OS_USERNAME"),
        "domain": _identity(env, "OS_USER_DOMAIN"),
    }


def _authentication(env: Mapping[str, str]) -> dict:
    auth_type = env.get("OS_AUTH_TYPE", "").lower()
    if (
        auth_type in {"v3applicationcredential", "applicationcredential"}
        or env.get("OS_APPLICATION_CREDENTIAL_ID")
        or env.get("OS_APPLICATION_CREDENTIAL_NAME")
    ):
        credential = {"secret": _required(env, "OS_APPLICATION_CREDENTIAL_SECRET")}
        if env.get("OS_APPLICATION_CREDENTIAL_ID"):
            credential["id"] = env["OS_APPLICATION_CREDENTIAL_ID"]
        else:
            credential.update(
                name=_required(env, "OS_APPLICATION_CREDENTIAL_NAME"), user=_user(env)
            )
        return {
            "auth": {
                "identity": {
                    "methods": ["application_credential"],
                    "application_credential": credential,
                }
            }
        }
    if auth_type not in {"", "password", "v3password"}:
        raise NetworkDiscoveryError("OPENSTACK_DISCOVERY_AUTH_UNSUPPORTED")
    project = _identity(env, "OS_PROJECT")
    if "name" in project:
        project["domain"] = _identity(env, "OS_PROJECT_DOMAIN")
    return {
        "auth": {
            "identity": {
                "methods": ["password"],
                "password": {
                    "user": {**_user(env), "password": _required(env, "OS_PASSWORD")},
                },
            },
            "scope": {"project": project},
        }
    }


def _https(url: str) -> str:
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise NetworkDiscoveryError("OPENSTACK_DISCOVERY_ENDPOINT_INVALID")
    return url.rstrip("/")


def _pages(client: httpx.Client, endpoint: str, collection: str, token: str) -> list:
    result, seen_ids, seen_markers = [], set(), set()
    params = {"limit": "1000"}
    while True:
        response = client.get(
            endpoint + "/" + collection,
            params=params,
            headers={"X-Auth-Token": token},
        )
        response.raise_for_status()
        data = response.json()
        for row in data[collection]:
            identifier = str(UUID(row["id"]))
            if identifier in seen_ids:
                raise NetworkDiscoveryError("OPENSTACK_DISCOVERY_PAGINATION_INVALID")
            seen_ids.add(identifier)
            result.append(row)
        links = [x for x in data.get(collection + "_links", []) if x["rel"] == "next"]
        if not links:
            return result
        # Neutron may advertise an internal URL. Borrow only its marker: never
        # forward the scoped token to a host supplied by a pagination response.
        markers = parse_qs(urlsplit(links[0]["href"]).query).get("marker", [])
        if (
            len(links) != 1
            or len(markers) != 1
            or not markers[0]
            or markers[0] in seen_markers
            or len(seen_markers) >= 10000
        ):
            raise NetworkDiscoveryError("OPENSTACK_DISCOVERY_PAGINATION_INVALID")
        seen_markers.add(markers[0])
        params["marker"] = markers[0]


def public_networks(networks: list, subnets: list) -> dict[str, dict]:
    """Only networks compatible with the single automatically assigned IPv4 NIC."""
    subnets_by_id = {str(UUID(s["id"])): s for s in subnets}
    names = Counter(n.get("name", "") for n in networks)
    result = {}
    for network in networks:
        if not (
            network.get("status") == "ACTIVE"
            and network.get("admin_state_up") is True
            and network.get("router:external") is True
        ):
            continue
        identifier = str(UUID(network["id"]))
        attached = [subnets_by_id.get(s) for s in network.get("subnets", [])]
        # Incomplete visibility cannot prove which IPv4 Neutron will assign.
        if not attached or any(s is None for s in attached):
            continue
        ipv4 = [s for s in attached if s["ip_version"] == 4]
        if len(ipv4) != 1:
            continue
        subnet = ipv4[0]
        cidr = ipaddress.ip_network(subnet["cidr"], strict=True)
        if (
            subnet["network_id"] != identifier
            or cidr.version != 4
            or not cidr.is_global
        ):
            continue
        pools = subnet.get("allocation_pools", [])
        if not any(
            ipaddress.ip_address(p["start"]) in cidr
            and ipaddress.ip_address(p["end"]) in cidr
            and int(ipaddress.ip_address(p["start"]))
            <= int(ipaddress.ip_address(p["end"]))
            for p in pools
        ):
            continue
        name = network.get("name", "")
        result[identifier] = {
            "network_id": identifier,
            "network_name": name,
            "subnet_id": str(UUID(subnet["id"])),
            "subnet_cidr": str(cidr),
            # Name-only history is safe only while that name remains unambiguous.
            "legacy_name": name if name and names[name] == 1 else None,
        }
    return dict(
        sorted(
            result.items(),
            key=lambda item: (
                item[1]["network_name"].casefold(),
                item[0],
            ),
        )
    )


def discover_networks(
    *,
    environ: Mapping[str, str] | None = None,
    client: httpx.Client | None = None,
) -> dict[str, dict]:
    env = os.environ if environ is None else environ
    owned = client is None
    if env.get("OS_INSECURE", "").lower() in {"1", "true", "yes"}:
        raise NetworkDiscoveryError("OPENSTACK_DISCOVERY_TLS_REQUIRED")
    if client is None:
        import ssl

        client = httpx.Client(
            timeout=30,
            follow_redirects=False,
            trust_env=False,
            verify=ssl.create_default_context(cafile=env.get("OS_CACERT") or None),
        )
    try:
        auth_url = _https(_required(env, "OS_AUTH_URL"))
        if not auth_url.endswith("/v3"):
            auth_url += "/v3"
        response = client.post(auth_url + "/auth/tokens", json=_authentication(env))
        response.raise_for_status()
        token = response.headers["X-Subject-Token"]
        region = _required(env, "OS_REGION_NAME")
        interface = env.get("OS_INTERFACE", "public")
        endpoints = {
            e["url"]
            for s in response.json()["token"]["catalog"]
            if s["type"] == "network"
            for e in s["endpoints"]
            if e["interface"] == interface
            and region in {e.get("region"), e.get("region_id")}
        }
        if len(endpoints) != 1:
            raise NetworkDiscoveryError("OPENSTACK_DISCOVERY_REGION_AMBIGUOUS")
        endpoint = _https(endpoints.pop())
        if not endpoint.endswith("/v2.0"):
            endpoint += "/v2.0"
        return public_networks(
            _pages(client, endpoint, "networks", token),
            _pages(client, endpoint, "subnets", token),
        )
    except NetworkDiscoveryError:
        raise
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError, OSError):
        raise NetworkDiscoveryError("OPENSTACK_DISCOVERY_FAILED") from None
    finally:
        if owned:
            client.close()
