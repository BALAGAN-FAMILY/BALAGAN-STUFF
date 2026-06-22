from tests.conftest import wait_for_url


def test_nginx_proxies_core_api_health(e2e_base_url: str) -> None:
    response = wait_for_url(f"{e2e_base_url}/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "core-api"}


def test_nginx_proxies_subscriptions_api_health(e2e_base_url: str) -> None:
    response = wait_for_url(f"{e2e_base_url}/subscriptions/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "subscriptions-api"}
