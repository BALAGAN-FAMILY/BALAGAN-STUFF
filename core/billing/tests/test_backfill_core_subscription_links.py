from billing.backfill_core_subscription_links import token_digest


def test_token_digest_extracts_stable_subscription_token() -> None:
    assert token_digest("https://core.example/subscriptions/token-value") == (
        "e6c02a5742ea9d4de588eb9b9de7bed43dc17011552186bed3e98b2c5958ff4a"
    )


def test_token_digest_rejects_missing_and_redacted_tokens() -> None:
    assert token_digest(None) is None
    assert (
        token_digest("https://core.example/subscriptions/%3Cstable-token-redacted%3E")
        is None
    )
