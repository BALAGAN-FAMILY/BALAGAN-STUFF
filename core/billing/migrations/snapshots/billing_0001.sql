-- Frozen from 0ce7e4c; never import current application models here.

CREATE TABLE customers (
	id VARCHAR(36) NOT NULL,
	telegram_id INTEGER NOT NULL,
	username VARCHAR(64),
	full_name VARCHAR(256),
	core_user_id VARCHAR(36),
	subscription_url TEXT,
	entitlement_expires_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (telegram_id),
	UNIQUE (core_user_id)
);

CREATE TABLE notifications (
	id VARCHAR(36) NOT NULL,
	telegram_id INTEGER NOT NULL,
	kind VARCHAR(32) NOT NULL,
	payload TEXT NOT NULL,
	status VARCHAR(16) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id)
);

CREATE TABLE plans (
	code VARCHAR(16) NOT NULL,
	display_name VARCHAR(64) NOT NULL,
	duration_days INTEGER NOT NULL,
	price_kopecks INTEGER NOT NULL,
	sort_order INTEGER NOT NULL,
	active BOOLEAN NOT NULL,
	PRIMARY KEY (code)
);

CREATE TABLE orders (
	id VARCHAR(36) NOT NULL,
	customer_id VARCHAR(36) NOT NULL,
	idempotency_key VARCHAR(128) NOT NULL,
	plan_code VARCHAR(16) NOT NULL,
	duration_days INTEGER NOT NULL,
	amount_kopecks INTEGER NOT NULL,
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
	UNIQUE (provider_payment_id)
);

CREATE TABLE payment_events (
	id VARCHAR(36) NOT NULL,
	order_id VARCHAR(36) NOT NULL,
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
	order_id VARCHAR(36) NOT NULL,
	status VARCHAR(24) NOT NULL,
	attempt_count INTEGER NOT NULL,
	available_at TIMESTAMP WITH TIME ZONE NOT NULL,
	last_error TEXT,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (order_id),
	FOREIGN KEY(order_id) REFERENCES orders (id) ON DELETE CASCADE
);
