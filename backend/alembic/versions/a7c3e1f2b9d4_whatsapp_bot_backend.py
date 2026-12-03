"""WhatsApp bot backend (M8): phone identity, account states, outbox, audit channel

Revision ID: a7c3e1f2b9d4
Revises: 0e2578e18d5d
Create Date: 2026-12-03 10:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "a7c3e1f2b9d4"
down_revision: str | Sequence[str] | None = "0e2578e18d5d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ACCOUNT_STATUS = postgresql.ENUM(
    "pending", "active", "denied", "deactivated", name="account_status"
)
CHANNEL_STATUS = postgresql.ENUM(
    "pending",
    "sending",
    "sent",
    "delivered",
    "read",
    "failed",
    "skipped",
    name="channel_status",
)


def upgrade() -> None:
    bind = op.get_bind()
    ACCOUNT_STATUS.create(bind)
    CHANNEL_STATUS.create(bind)

    # --- users
    op.add_column("users", sa.Column("phone_number", sa.String(16), nullable=True))
    op.create_unique_constraint("uq_users_phone_number", "users", ["phone_number"])
    op.alter_column("users", "email", existing_type=sa.String(254), nullable=True)
    op.alter_column(
        "users", "hashed_password", existing_type=sa.String(255), nullable=True
    )
    op.create_check_constraint(
        "ck_users_phone_or_email",
        "users",
        "phone_number IS NOT NULL OR email IS NOT NULL",
    )
    op.add_column(
        "users",
        sa.Column(
            "status",
            postgresql.ENUM(name="account_status", create_type=False),
            server_default="active",
            nullable=False,
        ),
    )
    op.execute("UPDATE users SET status = 'deactivated' WHERE NOT is_active")
    op.drop_column("users", "is_active")
    op.add_column(
        "users",
        sa.Column("decided_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
    )
    op.add_column(
        "users", sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "users",
        sa.Column(
            "mute_broadcasts",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )

    # --- notifications (outbox for the bot)
    op.add_column(
        "notifications",
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "notifications",
        sa.Column(
            "channel_status",
            postgresql.ENUM(name="channel_status", create_type=False),
            server_default="pending",
            nullable=False,
        ),
    )
    # Rows created before the bot existed were seen in the console; never send them.
    op.execute("UPDATE notifications SET channel_status = 'skipped'")
    op.add_column(
        "notifications",
        sa.Column("channel_attempts", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column(
        "notifications",
        sa.Column("channel_lease_until", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "notifications",
        sa.Column("channel_updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "notifications", sa.Column("wa_message_id", sa.String(128), nullable=True)
    )
    op.create_index(
        "ix_notifications_outbox",
        "notifications",
        ["id"],
        postgresql_where=sa.text("channel_status IN ('pending', 'sending')"),
    )
    op.create_index(
        "ix_notifications_wa_message_id", "notifications", ["wa_message_id"]
    )

    # --- audit_log
    op.add_column("audit_log", sa.Column("channel", sa.String(10), nullable=True))

    # --- RBAC: user:approve for Admin (Superadmin inherits it)
    op.execute(
        "INSERT INTO permissions (name) VALUES ('user:approve') "
        "ON CONFLICT (name) DO NOTHING"
    )
    op.execute(
        "INSERT INTO role_permission (role_id, permission_id) "
        "SELECT r.id, p.id FROM roles r, permissions p "
        "WHERE r.name = 'Admin' AND p.name = 'user:approve' ON CONFLICT DO NOTHING"
    )


def downgrade() -> None:
    op.execute("DELETE FROM permissions WHERE name = 'user:approve'")
    op.drop_column("audit_log", "channel")

    op.drop_index("ix_notifications_wa_message_id", table_name="notifications")
    op.drop_index("ix_notifications_outbox", table_name="notifications")
    for col in (
        "wa_message_id",
        "channel_updated_at",
        "channel_lease_until",
        "channel_attempts",
        "channel_status",
        "data",
    ):
        op.drop_column("notifications", col)

    # Accounts without an email or password can't exist in the old schema.
    op.execute(
        "DELETE FROM notifications WHERE user_id IN "
        "(SELECT id FROM users WHERE email IS NULL OR hashed_password IS NULL)"
    )
    op.execute("DELETE FROM users WHERE email IS NULL OR hashed_password IS NULL")
    op.drop_column("users", "mute_broadcasts")
    op.drop_column("users", "decided_at")
    op.drop_column("users", "decided_by")
    op.add_column(
        "users",
        sa.Column(
            "is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
    )
    op.execute("UPDATE users SET is_active = (status = 'active')")
    op.drop_column("users", "status")
    op.drop_constraint("ck_users_phone_or_email", "users", type_="check")
    op.alter_column(
        "users", "hashed_password", existing_type=sa.String(255), nullable=False
    )
    op.alter_column("users", "email", existing_type=sa.String(254), nullable=False)
    op.drop_constraint("uq_users_phone_number", "users", type_="unique")
    op.drop_column("users", "phone_number")

    CHANNEL_STATUS.drop(op.get_bind())
    ACCOUNT_STATUS.drop(op.get_bind())
