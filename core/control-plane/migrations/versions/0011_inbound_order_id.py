"""add operator-managed inbound subscription order

Revision ID: 0011
Revises: 0010
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # PostgreSQL appends added columns. Rebuild this small table so the
    # operator-facing columns are physically ordered as id, node_id, name,
    # status, order_id, ... in DBeaver and other schema browsers.
    op.execute(
        sa.text(
            """
            ALTER TABLE user_assignments
                DROP CONSTRAINT user_assignments_inbound_instance_id_fkey;
            ALTER TABLE traffic_counters
                DROP CONSTRAINT traffic_counters_inbound_instance_id_fkey;
            ALTER TABLE inbound_instances
                DROP CONSTRAINT inbound_instances_node_id_fkey;
            ALTER SEQUENCE inbound_instances_id_seq OWNED BY NONE;
            ALTER TABLE inbound_instances RENAME TO inbound_instances_legacy_0011;
            ALTER TABLE inbound_instances_legacy_0011
                RENAME CONSTRAINT inbound_instances_pkey TO inbound_instances_legacy_pkey;
            ALTER TABLE inbound_instances_legacy_0011
                RENAME CONSTRAINT inbound_instances_node_id_instance_id_key
                TO inbound_instances_legacy_node_instance_key;

            CREATE TABLE inbound_instances (
                id BIGINT NOT NULL DEFAULT nextval('inbound_instances_id_seq'::regclass),
                node_id BIGINT NOT NULL,
                name VARCHAR(256) NOT NULL DEFAULT '',
                status BOOLEAN NOT NULL DEFAULT TRUE,
                order_id INTEGER NOT NULL,
                instance_id VARCHAR(128) NOT NULL,
                inbound_type VARCHAR(128) NOT NULL,
                profile VARCHAR(128) NOT NULL,
                adapter VARCHAR(128) NOT NULL,
                runtime_status VARCHAR(16) NOT NULL,
                operations JSON NOT NULL,
                manifest JSON NOT NULL,
                created_at TIMESTAMPTZ NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL,
                CONSTRAINT inbound_instances_pkey PRIMARY KEY (id),
                CONSTRAINT inbound_instances_node_id_instance_id_key
                    UNIQUE (node_id, instance_id)
            );

            INSERT INTO inbound_instances (
                id, node_id, name, status, order_id, instance_id,
                inbound_type, profile, adapter, runtime_status,
                operations, manifest, created_at, updated_at
            )
            SELECT
                old.id,
                old.node_id,
                old.name,
                old.status,
                ROW_NUMBER() OVER (
                    ORDER BY
                        n.name,
                        CASE old.profile
                            WHEN 'vless-tcp' THEN 0
                            WHEN 'xhttp-direct' THEN 1
                            WHEN 'grpc' THEN 2
                            WHEN 'hysteria2' THEN 3
                            WHEN 'trojan-grpc' THEN 4
                            WHEN 'xhttp-cdn' THEN 5
                            ELSE 100
                        END,
                        old.instance_id
                ),
                old.instance_id,
                old.inbound_type,
                old.profile,
                old.adapter,
                old.runtime_status,
                old.operations,
                old.manifest,
                old.created_at,
                old.updated_at
            FROM inbound_instances_legacy_0011 old
            JOIN nodes n ON n.id = old.node_id;

            DROP TABLE inbound_instances_legacy_0011;
            ALTER SEQUENCE inbound_instances_id_seq
                OWNED BY inbound_instances.id;
            SELECT setval(
                'inbound_instances_id_seq',
                COALESCE((SELECT MAX(id) FROM inbound_instances), 1),
                true
            );

            ALTER TABLE inbound_instances
                ADD CONSTRAINT inbound_instances_node_id_fkey
                FOREIGN KEY (node_id) REFERENCES nodes(id) ON DELETE CASCADE;
            ALTER TABLE user_assignments
                ADD CONSTRAINT user_assignments_inbound_instance_id_fkey
                FOREIGN KEY (inbound_instance_id)
                REFERENCES inbound_instances(id) ON DELETE CASCADE;
            ALTER TABLE traffic_counters
                ADD CONSTRAINT traffic_counters_inbound_instance_id_fkey
                FOREIGN KEY (inbound_instance_id)
                REFERENCES inbound_instances(id) ON DELETE CASCADE;
            """
        )
    )


def downgrade() -> None:
    op.drop_column("inbound_instances", "order_id")
