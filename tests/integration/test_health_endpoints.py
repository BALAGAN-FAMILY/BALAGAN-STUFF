from tests.conftest import create_core_client, create_subscriptions_client


def test_core_api_health_endpoint() -> None:
    client = create_core_client()

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "core-api"}


def test_subscriptions_api_health_endpoint() -> None:
    client = create_subscriptions_client()

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "subscriptions-api"}
