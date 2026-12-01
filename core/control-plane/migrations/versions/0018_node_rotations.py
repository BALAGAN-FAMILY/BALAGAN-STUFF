"""Durable, administrator-confirmed node rotations and notification outbox.

Revision ID: 0018
Revises: 0017
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    uuid_default = (
        sa.text("gen_random_uuid()")
        if op.get_bind().dialect.name == "postgresql"
        else None
    )
    op.create_table(
        "node_rotations",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=uuid_default),
        sa.Column(
            "target_node_id", sa.BigInteger(), sa.ForeignKey("nodes.id"), nullable=False
        ),
        sa.Column("source_name", sa.String(63), nullable=False),
        sa.Column("stage", sa.String(32), nullable=False),
        sa.Column("active_slot", sa.String(63), unique=True),
        sa.Column("actor_admin_id", sa.BigInteger(), nullable=False),
        sa.Column("approved_by", sa.BigInteger()),
        sa.Column("rejected_by", sa.BigInteger()),
        sa.Column("cancelled_by", sa.BigInteger()),
        sa.Column("candidate_id", sa.String(128)),
        sa.Column("candidate_ip", sa.String(45)),
        sa.Column("test_hostname", sa.String(253)),
        sa.Column("test_subscription_url", sa.Text()),
        sa.Column("old_server_id", sa.String(128)),
        sa.Column("old_server_ip", sa.String(45)),
        sa.Column("old_provider", sa.String(63)),
        sa.Column("old_retirement_mode", sa.String(16), nullable=False),
        sa.Column("selected_network", sa.String(63)),
        sa.Column("attempted_networks", sa.JSON(), nullable=False),
        sa.Column("switched_at", sa.DateTime(timezone=True)),
        sa.Column("retirement_at", sa.DateTime(timezone=True)),
        sa.Column("cleanup_completed_at", sa.DateTime(timezone=True)),
        sa.Column("test_cleanup_completed_at", sa.DateTime(timezone=True)),
        sa.Column("old_retired_at", sa.DateTime(timezone=True)),
        sa.Column("rollback_completed_at", sa.DateTime(timezone=True)),
        sa.Column("failed_stage", sa.String(32)),
        sa.Column("failure_code", sa.String(64)),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("runtime_state", sa.JSON(), nullable=False),
        sa.Column("commands_fenced", sa.Boolean(), nullable=False),
        sa.Column("dispatch_fenced", sa.Boolean(), nullable=False),
        sa.Column("migration_applied_at", sa.DateTime(timezone=True)),
        sa.Column("migration_started_at", sa.DateTime(timezone=True)),
        sa.Column(
            "retry_of_id", sa.Uuid(), sa.ForeignKey("node_rotations.id"), unique=True
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "stage IN ('confirmation','queued','provisioning','awaiting_test',"
            "'migrating','switched','waiting_retirement','complete','cleanup',"
            "'rejected','cancelled','failed','rolling_back')",
            name="ck_rotation_stage",
        ),
        sa.CheckConstraint(
            "(stage IN ('complete','rejected','cancelled') AND active_slot IS NULL) OR "
            "(stage NOT IN ('complete','rejected','cancelled') AND "
            "active_slot IS NOT NULL AND active_slot = source_name)",
            name="ck_rotation_active_slot",
        ),
        sa.CheckConstraint(
            "test_subscription_url IS NULL OR test_subscription_url LIKE 'fernet:v1:%'",
            name="ck_rotation_preview_encrypted",
        ),
        sa.CheckConstraint(
            "old_retirement_mode IN ('manual','managed')",
            name="ck_rotation_retirement_mode",
        ),
        sa.CheckConstraint(
            "version >= 1 AND attempt_count >= 0", name="ck_rotation_version"
        ),
    )
    op.create_index(
        "ix_node_rotations_source_created",
        "node_rotations",
        ["source_name", "created_at"],
    )
    op.create_table(
        "node_rotation_events",
        sa.Column("id", sa.Uuid(), primary_key=True, server_default=uuid_default),
        sa.Column(
            "operation_id",
            sa.Uuid(),
            sa.ForeignKey("node_rotations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("stage", sa.String(32), nullable=False),
        sa.Column("notification_pending", sa.Boolean(), nullable=False),
        sa.Column("delivered_admin_ids", sa.JSON(), nullable=False),
        sa.Column("notification_attempts", sa.Integer(), nullable=False),
        sa.Column(
            "notification_available_at", sa.DateTime(timezone=True), nullable=False
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "operation_id", "sequence", name="uq_rotation_event_sequence"
        ),
    )
    op.create_index(
        "ix_rotation_events_pending",
        "node_rotation_events",
        ["notification_pending", "notification_available_at"],
    )


def downgrade() -> None:
    op.drop_table("node_rotation_events")
    op.drop_table("node_rotations")
