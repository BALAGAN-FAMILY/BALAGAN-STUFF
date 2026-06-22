from tests.conftest import wait_for_url


def test_nginx_proxies_core_internal_check_subscriptions(e2e_base_url: str) -> None:
    response = wait_for_url(f"{e2e_base_url}/api/internal/check-subscriptions")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "service": "core-api",
        "subscriptions_api": {
            "status": "ok",
            "service": "subscriptions-api",
        },
        "error": None,
    }
