import pytest
from pydantic import ValidationError

from billing.config import Settings


def test_test_provider_is_forbidden_in_production() -> None:
    with pytest.raises(ValidationError, match="forbidden"):
        Settings(
            app_env="production",
            provider="test",
            service_api_key="service-key",
            test_signing_key="test-key",
            core_admin_key="core-key",
        )


def test_unknown_real_adapter_fails_closed_until_credentials_exist() -> None:
    with pytest.raises(ValidationError, match="not configured"):
        Settings(
            app_env="production",
            provider="yookassa",
            service_api_key="service-key",
            core_admin_key="core-key",
        )


def test_test_payments_are_deny_by_default() -> None:
    settings = Settings(
        app_env="test",
        provider="test",
        service_api_key="service-key",
        test_signing_key="test-key",
        core_admin_key="core-key",
    )
    assert settings.test_payer_ids == []
