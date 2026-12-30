"""phone alerts — which person's reminders go to Telegram, and those waiting to go

Mirrors profiles.phone_alerts and phone_messages in artifacts/schema.sql.

Revision ID: 0007_phone_alerts
Revises: 0006_assistant
"""

from __future__ import annotations

from alembic import op

revision = "0007_phone_alerts"
down_revision = "0006_assistant"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE profiles"
        " ADD COLUMN IF NOT EXISTS phone_alerts BOOLEAN NOT NULL DEFAULT false"
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_profiles_phone"
        " ON profiles (phone_alerts) WHERE phone_alerts"
    )
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS phone_messages (
            id         BIGSERIAL PRIMARY KEY,
            user_id    UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
            text       TEXT NOT NULL,
            attempts   INT NOT NULL DEFAULT 0,
            try_after  TIMESTAMPTZ NOT NULL DEFAULT now(),
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS phone_messages")
    op.execute("ALTER TABLE profiles DROP COLUMN IF EXISTS phone_alerts")
