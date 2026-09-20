# Billing data model

`customers` is identified only by `telegram_id`. The Billing database does not store a Core user ID. `is_admin BOOLEAN NOT NULL DEFAULT FALSE` is the source of truth for Telegram Bot administrator access; PostgreSQL represents it as `TRUE`/`FALSE` (and DBeaver normally renders it as a checkbox), not as a MySQL `BINARY` value.

`subscriptions` contains one row for every issued subscription, so one Telegram user can have any number of subscriptions. Each row stores its plan, status, dates, source (`admin`, `test`, or `yookassa`) and the stable Core subscription URL after provisioning.

Core contains one user and one stable subscription URL for each `telegram_id`. The Billing worker calculates the effective expiry as the maximum expiry among that user's active and pending subscriptions. A `reg_*` subscription keeps the effective Core access tier at `regions`.

All database primary and foreign keys are autoincrementing `BIGINT` values. `plans.code` is a unique business code; the numeric `plans.id` is its primary key.

Prices in the Billing database and API are stored in rubles. The payment-provider adapter converts rubles to kopecks only when building an external payment request.

`discount_promos` stores an independently managed discount percentage, expiry,
usage limit and current reservation/consumption count. `customers` may select one
promo for the next order. `promo_redemptions` records the durable state
`reserved`, `consumed` or `released` for each discounted order.

`orders.base_amount_rubles`, `orders.discount_amount_rubles` and
`orders.amount_rubles` are an immutable price snapshot. The provider receives
and Billing verifies `amount_rubles`. A reservation increments the promo counter
when the order is created, becomes consumed after payment, and is released after
cancellation. Partner attribution remains a separate relation and can be applied
by the same textual code without changing this lifecycle.

The `admin_actions` table and its API/UI were removed. Operational history remains in orders, payment events, notifications, and Core's `audit_log`.

Administrator access can be granted and revoked directly in PostgreSQL:

```sql
UPDATE customers SET is_admin = TRUE WHERE telegram_id = 123456789;
UPDATE customers SET is_admin = FALSE WHERE telegram_id = 123456789;
```

Every `/internal/v1/admin/*` request requires both the service key and the
operator's Telegram ID in `X-Actor-Telegram-Id`; Billing checks the flag again
instead of trusting the Bot UI.

Log retention and cleanup are intentionally deferred until a separate policy is agreed.
