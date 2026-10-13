-- Frozen from 86b179f; never import current application models here.

CREATE TABLE notifications (
	id BIGSERIAL NOT NULL,
	telegram_id BIGINT NOT NULL,
	kind VARCHAR(32) NOT NULL,
	payload TEXT NOT NULL,
	status VARCHAR(16) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id)
);

CREATE TABLE partners (
	id BIGSERIAL NOT NULL,
	telegram_id BIGINT,
	name VARCHAR(128) NOT NULL,
	ref_code VARCHAR(64) NOT NULL,
	promo_code VARCHAR(64),
	is_active BOOLEAN NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (telegram_id),
	UNIQUE (ref_code),
	UNIQUE (promo_code)
);

CREATE TABLE plans (
	id BIGSERIAL NOT NULL,
	code VARCHAR(16) NOT NULL,
	display_name VARCHAR(64) NOT NULL,
	access_tier VARCHAR(16) NOT NULL,
	duration_days INTEGER NOT NULL,
	price_rubles INTEGER NOT NULL,
	sort_order INTEGER NOT NULL,
	active BOOLEAN NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (code)
);

CREATE TABLE customers (
	id BIGSERIAL NOT NULL,
	telegram_id BIGINT NOT NULL,
	username VARCHAR(64),
	full_name VARCHAR(256),
	partner_id BIGINT,
	first_started_at TIMESTAMP WITH TIME ZONE,
	referred_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (telegram_id),
	FOREIGN KEY(partner_id) REFERENCES partners (id) ON DELETE RESTRICT
);

CREATE TABLE subscriptions (
	id BIGSERIAL NOT NULL,
	telegram_id BIGINT NOT NULL,
	status VARCHAR(16) NOT NULL,
	plan_code VARCHAR(16) NOT NULL,
	subscription_url TEXT,
	issued_at TIMESTAMP WITH TIME ZONE,
	expires_at TIMESTAMP WITH TIME ZONE,
	issued_by VARCHAR(16) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(plan_code) REFERENCES plans (code) ON DELETE RESTRICT
);

CREATE INDEX ix_subscriptions_telegram_id ON subscriptions (telegram_id);
CREATE TABLE orders (
	id BIGSERIAL NOT NULL,
	customer_id BIGINT NOT NULL,
	subscription_id BIGINT,
	idempotency_key VARCHAR(128) NOT NULL,
	plan_code VARCHAR(16) NOT NULL,
	access_tier VARCHAR(16) NOT NULL,
	duration_days INTEGER NOT NULL,
	amount_rubles INTEGER NOT NULL,
	currency VARCHAR(3) NOT NULL,
	provider VARCHAR(32) NOT NULL,
	provider_payment_id VARCHAR(128),
	status VARCHAR(24) NOT NULL,
	target_expires_at TIMESTAMP WITH TIME ZONE,
	last_error TEXT,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (customer_id, idempotency_key),
	FOREIGN KEY(customer_id) REFERENCES customers (id) ON DELETE CASCADE,
	FOREIGN KEY(subscription_id) REFERENCES subscriptions (id) ON DELETE SET NULL,
	UNIQUE (provider_payment_id)
);

CREATE TABLE payment_events (
	id BIGSERIAL NOT NULL,
	order_id BIGINT NOT NULL,
	provider VARCHAR(32) NOT NULL,
	provider_event_id VARCHAR(128) NOT NULL,
	event_type VARCHAR(64) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (provider, provider_event_id),
	FOREIGN KEY(order_id) REFERENCES orders (id) ON DELETE CASCADE
);

CREATE TABLE provision_jobs (
	order_id BIGINT NOT NULL,
	status VARCHAR(24) NOT NULL,
	attempt_count INTEGER NOT NULL,
	available_at TIMESTAMP WITH TIME ZONE NOT NULL,
	last_error TEXT,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (order_id),
	FOREIGN KEY(order_id) REFERENCES orders (id) ON DELETE CASCADE
);
