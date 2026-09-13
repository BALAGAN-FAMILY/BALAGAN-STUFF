from __future__ import annotations

import argparse
import hashlib
import os
from collections import defaultdict
from datetime import datetime
from urllib.parse import unquote, urlparse

from sqlalchemy import create_engine, text


def token_digest(subscription_url: str | None) -> str | None:
    if not subscription_url:
        return None
    token = unquote(urlparse(subscription_url).path).rstrip("/").rsplit("/", 1)[-1]
    if not token or token == "<stable-token-redacted>":  # noqa: S105
        return None
    return hashlib.sha256(token.encode()).hexdigest()


def backfill(core_database_url: str, billing_database_url: str) -> tuple[int, int]:
    core_engine = create_engine(core_database_url)
    billing_engine = create_engine(billing_database_url)
    try:
        with core_engine.connect() as connection:
            core_ids = {
                token_hash: subscription_id
                for subscription_id, token_hash in connection.execute(
                    text("SELECT subscription_id, token_hash FROM subscription_tokens")
                )
            }
            order_ids = {
                int(key.removeprefix("billing:")): subscription_id
                for key, subscription_id in connection.execute(
                    text(
                        "SELECT key, subscription_id FROM idempotency_records "
                        "WHERE operation = 'user.create' AND key LIKE 'billing:%'"
                    )
                )
                if key.removeprefix("billing:").isdigit()
            }
            account_subscriptions: dict[int, list[tuple[int, str, datetime | None]]] = (
                defaultdict(list)
            )
            for (
                subscription_id,
                telegram_id,
                access_tier,
                expires_at,
            ) in connection.execute(
                text(
                    "SELECT subscription.id, users.telegram_id, "
                    "subscription.access_tier, subscription.expires_at "
                    "FROM subscriptions AS subscription "
                    "JOIN users ON users.id = subscription.user_id "
                    "WHERE users.telegram_id IS NOT NULL"
                )
            ):
                account_subscriptions[telegram_id].append(
                    (subscription_id, access_tier, expires_at)
                )
        matched = 0
        unmatched = 0
        with billing_engine.begin() as connection:
            rows = connection.execute(
                text(
                    "SELECT subscription.id, subscription.subscription_url, "
                    "subscription.core_subscription_id, orders.id, "
                    "subscription.telegram_id, subscription.plan_code, "
                    "subscription.expires_at "
                    "FROM subscriptions AS subscription "
                    "LEFT JOIN orders ON orders.subscription_id = subscription.id "
                    "ORDER BY subscription.id FOR UPDATE OF subscription"
                )
            )
            for (
                billing_id,
                subscription_url,
                existing_id,
                order_id,
                telegram_id,
                plan_code,
                expires_at,
            ) in rows:
                digest = token_digest(subscription_url)
                core_subscription_id = core_ids.get(digest) or order_ids.get(order_id)
                if core_subscription_id is None:
                    candidates = account_subscriptions.get(telegram_id, [])
                    expected_tier = (
                        "regions" if plan_code.startswith("reg_") else "standard"
                    )
                    exact = [
                        item
                        for item in candidates
                        if item[1] == expected_tier
                        and expires_at is not None
                        and item[2] is not None
                        and abs((item[2] - expires_at).total_seconds()) < 300
                    ]
                    if len(exact) == 1:
                        core_subscription_id = exact[0][0]
                    elif len(candidates) == 1:
                        core_subscription_id = candidates[0][0]
                if core_subscription_id is None:
                    unmatched += 1
                    continue
                if existing_id is not None and existing_id != core_subscription_id:
                    raise RuntimeError(
                        f"billing subscription {billing_id} has a conflicting Core link"
                    )
                connection.execute(
                    text(
                        "UPDATE subscriptions SET core_subscription_id = :core_id "
                        "WHERE id = :billing_id"
                    ),
                    {"core_id": core_subscription_id, "billing_id": billing_id},
                )
                matched += 1
        return matched, unmatched
    finally:
        core_engine.dispose()
        billing_engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--core-database-url",
        default=os.getenv("BALAGAN_CORE_DATABASE_URL"),
    )
    parser.add_argument(
        "--billing-database-url",
        default=os.getenv("BALAGAN_BILLING_DATABASE_URL"),
    )
    args = parser.parse_args()
    if not args.core_database_url or not args.billing_database_url:
        parser.error("both Core and Billing database URLs are required")
    matched, unmatched = backfill(
        args.core_database_url,
        args.billing_database_url,
    )
    print(f"matched={matched} unmatched={unmatched}")


if __name__ == "__main__":
    main()
