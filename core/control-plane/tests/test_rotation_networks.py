from __future__ import annotations

from copy import deepcopy
from uuid import uuid4

import httpx
import pytest

from control_plane.rotation_infra import (
    InfrastructureBackend,
    InfrastructureError,
    Journal,
)
from control_plane.rotation_networks import (
    NetworkDiscoveryError,
    discover_networks,
    public_networks,
)


def inventory(name="Unlisted-Internet-08"):
    network_id, subnet_id = str(uuid4()), str(uuid4())
    network = {
        "id": network_id,
        "name": name,
        "status": "ACTIVE",
        "admin_state_up": True,
        "router:external": True,
        "shared": True,
        "subnets": [subnet_id],
    }
    subnet = {
        "id": subnet_id,
        "network_id": network_id,
        "ip_version": 4,
        "cidr": "31.59.37.0/24",
        "allocation_pools": [{"start": "31.59.37.2", "end": "31.59.37.254"}],
    }
    return network, subnet


def test_all_names_and_duplicate_names_use_stable_network_ids():
    networks, subnets = zip(
        *(
            inventory(name)
            for name in [
                "Internet-19",
                "Unlisted-Internet-08",
                "Other public network",
                "same",
                "same",
                "",
            ]
        ),
        strict=True,
    )
    pool = public_networks(list(networks), list(subnets))
    assert set(pool) == {n["id"] for n in networks}
    assert {v["network_name"] for v in pool.values()} == {n["name"] for n in networks}
    assert all(
        v["legacy_name"] is None for v in pool.values() if v["network_name"] == "same"
    )


@pytest.mark.parametrize(
    "change",
    [
        "private",
        "disabled",
        "down",
        "ipv6",
        "private_cidr",
        "no_pool",
        "bad_pool",
        "two_ipv4",
        "hidden_subnet",
        "foreign_subnet",
    ],
)
def test_exclude_networks_incompatible_with_public_single_ipv4(change):
    network, subnet = inventory()
    subnets = [subnet]
    if change == "private":
        network["router:external"] = False
    elif change == "disabled":
        network["admin_state_up"] = False
    elif change == "down":
        network["status"] = "DOWN"
    elif change == "ipv6":
        subnet.update(ip_version=6, cidr="2001:db8::/64")
    elif change == "private_cidr":
        subnet["cidr"] = "10.0.0.0/24"
    elif change == "no_pool":
        subnet["allocation_pools"] = []
    elif change == "bad_pool":
        subnet["allocation_pools"] = [{"start": "31.59.38.2", "end": "31.59.38.5"}]
    elif change == "two_ipv4":
        extra = {**deepcopy(subnet), "id": str(uuid4())}
        network["subnets"].append(extra["id"])
        subnets.append(extra)
    elif change == "hidden_subnet":
        network["subnets"].append(str(uuid4()))
    elif change == "foreign_subnet":
        subnet["network_id"] = str(uuid4())
    assert public_networks([network], subnets) == {}


def environment():
    return {
        "OS_AUTH_URL": "https://identity.example/identity",
        "OS_USERNAME": "operator",
        "OS_PASSWORD": "synthetic-private-password",
        "OS_USER_DOMAIN_NAME": "users",
        "OS_PROJECT_NAME": "vpn",
        "OS_PROJECT_DOMAIN_ID": "default",
        "OS_REGION_NAME": "region-a",
    }


def test_discovery_paginates_all_networks_and_subnets_without_leaking_token():
    first, first_subnet = inventory("Internet-01")
    last, last_subnet = inventory("Unlisted-Internet-08")
    requests = []

    def respond(request):
        requests.append(request)
        if request.url.host == "identity.example":
            assert request.url.path == "/identity/v3/auth/tokens"
            assert "X-Auth-Token" not in request.headers
            return httpx.Response(
                201,
                headers={"X-Subject-Token": "scoped-test-token"},
                json={
                    "token": {
                        "catalog": [
                            {
                                "type": "network",
                                "endpoints": [
                                    {
                                        "interface": "public",
                                        "region": "region-a",
                                        "url": "https://network.example",
                                    },
                                    {
                                        "interface": "public",
                                        "region": "other",
                                        "url": "https://wrong.example",
                                    },
                                ],
                            }
                        ]
                    },
                },
            )
        assert request.url.host == "network.example"
        assert request.headers["X-Auth-Token"] == "scoped-test-token"
        collection = request.url.path.rsplit("/", 1)[-1]
        one, two = (
            (first, last) if collection == "networks" else (first_subnet, last_subnet)
        )
        if "marker" not in request.url.params:
            return httpx.Response(
                200,
                json={
                    collection: [one],
                    collection + "_links": [
                        {
                            "rel": "next",
                            "href": "https://untrusted.example/v2.0/"
                            + collection
                            + "?marker="
                            + one["id"],
                        }
                    ],
                },
            )
        assert request.url.params["marker"] == one["id"]
        return httpx.Response(200, json={collection: [two]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = discover_networks(environ=environment(), client=client)
    assert set(result) == {first["id"], last["id"]}
    assert len(requests) == 5


@pytest.mark.parametrize("auth", ["password", "application-id", "application-name"])
def test_supported_auth_payloads_and_safe_failure(auth):
    import json

    env = environment()
    if auth.startswith("application"):
        env["OS_AUTH_TYPE"] = "v3applicationcredential"
        env["OS_APPLICATION_CREDENTIAL_SECRET"] = "synthetic-app-secret"
        env[
            "OS_APPLICATION_CREDENTIAL_" + ("ID" if auth.endswith("id") else "NAME")
        ] = "app"

    def respond(request):
        payload = json.loads(request.content)["auth"]
        if auth == "password":
            assert payload["scope"]["project"] == {
                "name": "vpn",
                "domain": {"id": "default"},
            }
        else:
            assert payload["identity"]["methods"] == ["application_credential"]
            assert "scope" not in payload
        return httpx.Response(
            401, text="synthetic-private-password synthetic-app-secret"
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(NetworkDiscoveryError) as error:
            discover_networks(environ=env, client=client)
    assert str(error.value) == "OPENSTACK_DISCOVERY_FAILED"


@pytest.mark.parametrize(
    "problem", ["http", "ambiguous_region", "pagination", "duplicate"]
)
def test_discovery_fails_closed_on_bad_endpoints_and_pagination(problem):
    network, subnet = inventory()

    def respond(request):
        if request.url.host == "identity.example":
            endpoint = {
                "interface": "public",
                "region": "region-a",
                "url": "https://network.example",
            }
            if problem == "http":
                endpoint["url"] = "http://network.example"
            endpoints = [endpoint]
            if problem == "ambiguous_region":
                endpoints.append({**endpoint, "url": "https://other.example"})
            return httpx.Response(
                201,
                headers={"X-Subject-Token": "test-token"},
                json={
                    "token": {"catalog": [{"type": "network", "endpoints": endpoints}]},
                },
            )
        return httpx.Response(
            200,
            json={
                "networks": [network, network] if problem == "duplicate" else [network],
                "networks_links": [
                    {"rel": "next", "href": "https://network.example/no-marker"}
                ],
            },
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(NetworkDiscoveryError):
            discover_networks(environ=environment(), client=client)


def test_insecure_discovery_rejected():
    with pytest.raises(NetworkDiscoveryError, match="TLS_REQUIRED"):
        discover_networks(environ={**environment(), "OS_INSECURE": "true"})


def test_selection_exhausts_all_networks_and_pins_resume_without_api(
    tmp_path, monkeypatch
):
    from types import SimpleNamespace

    from control_plane.rotation_infra import RotationManifest
    import control_plane.rotation_networks as discovery

    pairs = [inventory("Internet-" + str(i)) for i in range(1, 20)]
    pairs[7][0]["name"] = "Unlisted-Internet-08"
    pool = public_networks([n for n, _ in pairs], [s for _, s in pairs])
    manifest = RotationManifest(
        tmp_path, tmp_path / "state", {}, {"inputs": {}}, {}, {}
    )
    backend = InfrastructureBackend(manifest)
    monkeypatch.setattr(discovery, "discover_networks", lambda: pool)
    op = SimpleNamespace(
        attempted_networks=[key for key in pool if key != pairs[7][0]["id"]]
    )
    journal = Journal(manifest.state_root, str(uuid4()))
    selected = backend.network_inputs(op, journal)
    assert selected["network_name"] == "Unlisted-Internet-08"
    assert journal.data["network"] == pairs[7][0]["id"]
    monkeypatch.setattr(
        discovery, "discover_networks", lambda: pytest.fail("resume queried live API")
    )
    assert (
        backend.network_inputs(op, Journal(manifest.state_root, journal.id)) == selected
    )
    monkeypatch.setattr(discovery, "discover_networks", lambda: pool)
    op.attempted_networks = list(pool)
    with pytest.raises(InfrastructureError, match="NETWORKS_EXHAUSTED"):
        backend.network_inputs(op, Journal(manifest.state_root, str(uuid4())))


def test_legacy_name_attempts_are_not_retried(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from control_plane.rotation_infra import RotationManifest
    import control_plane.rotation_networks as discovery

    network, subnet = inventory("Internet-01")
    pool = public_networks([network], [subnet])
    manifest = RotationManifest(tmp_path, tmp_path / "state", {}, {}, {}, {})
    monkeypatch.setattr(discovery, "discover_networks", lambda: pool)
    with pytest.raises(InfrastructureError, match="NETWORKS_EXHAUSTED"):
        InfrastructureBackend(manifest).network_inputs(
            SimpleNamespace(attempted_networks=["Internet-01"]),
            Journal(manifest.state_root, str(uuid4())),
        )


@pytest.mark.parametrize("omit_cidr", [False, True])
def test_old_tfvars_resume_without_catalogue(tmp_path, monkeypatch, omit_cidr):
    from types import SimpleNamespace

    from control_plane.rotation_infra import RotationManifest, write_private

    manifest = RotationManifest(tmp_path, tmp_path / "state", {}, {}, {}, {})
    backend = InfrastructureBackend(manifest)
    journal = Journal(manifest.state_root, str(uuid4()))
    journal.save(network="Internet-01")
    inputs = {
        "network_name": "Internet-01",
        "network_id": str(uuid4()),
        "subnet_id": str(uuid4()),
        "subnet_cidr": None,
    }
    saved = {**inputs, "attempt_id": journal.id}
    if omit_cidr:
        saved.pop("subnet_cidr")
    write_private(
        journal.root / "terraform/inputs.tfvars.json",
        saved,
    )
    monkeypatch.setattr(
        backend, "network_pool", lambda: pytest.fail("resume queried live API")
    )
    expected = {k: v for k, v in inputs.items() if k != "subnet_cidr" or not omit_cidr}
    assert (
        backend.network_inputs(SimpleNamespace(attempted_networks=[]), journal)
        == expected
    )
