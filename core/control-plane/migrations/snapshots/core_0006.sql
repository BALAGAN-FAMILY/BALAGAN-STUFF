-- Frozen from 86b179f; never import current application models here.

CREATE TABLE audit_log (
	id BIGSERIAL NOT NULL,
	actor VARCHAR(128) NOT NULL,
	operation VARCHAR(128) NOT NULL,
	target_type VARCHAR(64) NOT NULL,
	target_id VARCHAR(128) NOT NULL,
	before JSON,
	after JSON,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id)
);

CREATE TABLE enrollment_tokens (
	id BIGSERIAL NOT NULL,
	token_hash VARCHAR(64) NOT NULL,
	requested_name VARCHAR(63) NOT NULL,
	pool VARCHAR(63),
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
	consumed_at TIMESTAMP WITH TIME ZONE,
	request_nonce VARCHAR(128),
	csr_hash VARCHAR(64),
	response JSON,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (token_hash)
);

CREATE TABLE nodes (
	id BIGSERIAL NOT NULL,
	name VARCHAR(63) NOT NULL,
	pool VARCHAR(63),
	status VARCHAR(16) NOT NULL,
	desired_revision INTEGER NOT NULL,
	applied_revision INTEGER NOT NULL,
	last_seen TIMESTAMP WITH TIME ZONE,
	connected BOOLEAN NOT NULL,
	capability_hash VARCHAR(71),
	capabilities JSON NOT NULL,
	versions JSON NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (name)
);

CREATE TABLE users (
	id BIGSERIAL NOT NULL,
	telegram_id BIGINT,
	status VARCHAR(16) NOT NULL,
	generation INTEGER NOT NULL,
	access_tier VARCHAR(16) NOT NULL,
	expires_at TIMESTAMP WITH TIME ZONE,
	suspended_at TIMESTAMP WITH TIME ZONE,
	deletion_due_at TIMESTAMP WITH TIME ZONE,
	deleted_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (telegram_id)
);

CREATE INDEX ix_users_active_expiry ON users (status, expires_at);
CREATE TABLE commands (
	id BIGSERIAL NOT NULL,
	node_id BIGINT NOT NULL,
	user_id BIGINT,
	user_generation INTEGER,
	command_type VARCHAR(64) NOT NULL,
	desired_revision INTEGER NOT NULL,
	payload JSON NOT NULL,
	status VARCHAR(16) NOT NULL,
	attempt_count INTEGER NOT NULL,
	available_at TIMESTAMP WITH TIME ZONE NOT NULL,
	deadline TIMESTAMP WITH TIME ZONE NOT NULL,
	result JSON,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(node_id) REFERENCES nodes (id) ON DELETE CASCADE,
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE INDEX ix_commands_retry ON commands (status, available_at);
CREATE TABLE idempotency_records (
	key VARCHAR(128) NOT NULL,
	operation VARCHAR(64) NOT NULL,
	user_id BIGINT NOT NULL,
	encrypted_token TEXT NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (key),
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE TABLE inbound_instances (
	id BIGSERIAL NOT NULL,
	node_id BIGINT NOT NULL,
	instance_id VARCHAR(128) NOT NULL,
	inbound_type VARCHAR(128) NOT NULL,
	profile VARCHAR(128) NOT NULL,
	adapter VARCHAR(128) NOT NULL,
	status VARCHAR(16) NOT NULL,
	operations JSON NOT NULL,
	manifest JSON NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (node_id, instance_id),
	FOREIGN KEY(node_id) REFERENCES nodes (id) ON DELETE CASCADE
);

CREATE TABLE node_credentials (
	id BIGSERIAL NOT NULL,
	node_id BIGINT NOT NULL,
	fingerprint VARCHAR(71) NOT NULL,
	serial VARCHAR(64) NOT NULL,
	not_before TIMESTAMP WITH TIME ZONE NOT NULL,
	not_after TIMESTAMP WITH TIME ZONE NOT NULL,
	revoked_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(node_id) REFERENCES nodes (id) ON DELETE CASCADE,
	UNIQUE (fingerprint),
	UNIQUE (serial)
);

CREATE TABLE node_reports (
	id BIGSERIAL NOT NULL,
	node_id BIGINT NOT NULL,
	report_type VARCHAR(32) NOT NULL,
	sequence INTEGER NOT NULL,
	report_hash VARCHAR(71),
	payload JSON NOT NULL,
	observed_at TIMESTAMP WITH TIME ZONE NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (node_id, report_type),
	FOREIGN KEY(node_id) REFERENCES nodes (id) ON DELETE CASCADE
);

CREATE TABLE subscriptions (
	id BIGSERIAL NOT NULL,
	user_id BIGINT NOT NULL,
	token_hash VARCHAR(64) NOT NULL,
	status VARCHAR(16) NOT NULL,
	revoked_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (user_id),
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE,
	UNIQUE (token_hash)
);

CREATE TABLE command_outbox (
	id BIGSERIAL NOT NULL,
	command_id BIGINT NOT NULL,
	status VARCHAR(16) NOT NULL,
	attempt_count INTEGER NOT NULL,
	available_at TIMESTAMP WITH TIME ZONE NOT NULL,
	delivered_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (command_id),
	FOREIGN KEY(command_id) REFERENCES commands (id) ON DELETE CASCADE
);

CREATE TABLE traffic_counters (
	id BIGSERIAL NOT NULL,
	user_id BIGINT NOT NULL,
	inbound_instance_id BIGINT NOT NULL,
	last_upload_bytes BIGINT NOT NULL,
	last_download_bytes BIGINT NOT NULL,
	upload_bytes BIGINT NOT NULL,
	download_bytes BIGINT NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (user_id, inbound_instance_id),
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE,
	FOREIGN KEY(inbound_instance_id) REFERENCES inbound_instances (id) ON DELETE CASCADE
);

CREATE TABLE user_assignments (
	id BIGSERIAL NOT NULL,
	user_id BIGINT NOT NULL,
	user_generation INTEGER NOT NULL,
	inbound_instance_id BIGINT NOT NULL,
	desired_status VARCHAR(16) NOT NULL,
	actual_status VARCHAR(16) NOT NULL,
	desired_revision INTEGER NOT NULL,
	last_error JSON,
	last_attempt_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (user_id, user_generation, inbound_instance_id),
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE,
	FOREIGN KEY(inbound_instance_id) REFERENCES inbound_instances (id) ON DELETE CASCADE
);

CREATE INDEX ix_assignments_reconcile ON user_assignments (desired_status, actual_status);
CREATE TABLE client_configs (
	id BIGSERIAL NOT NULL,
	assignment_id BIGINT NOT NULL,
	config_type VARCHAR(64) NOT NULL,
	media_type VARCHAR(128) NOT NULL,
	content TEXT NOT NULL,
	content_hash VARCHAR(71) NOT NULL,
	produced_revision INTEGER NOT NULL,
	published BOOLEAN NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (assignment_id, content_hash),
	FOREIGN KEY(assignment_id) REFERENCES user_assignments (id) ON DELETE CASCADE
);
