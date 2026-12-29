"""assistant — household profiles, lists, reminders, memories, turns, documents

Mirrors the ASSISTANT section of artifacts/schema.sql.

Revision ID: 0006_assistant
Revises: 0005_conversation_events
"""

from __future__ import annotations

from alembic import op

revision = "0006_assistant"
down_revision = "0005_conversation_events"
branch_labels = None
depends_on = None

_TABLES = (
    "assistant_documents",
    "assistant_turns",
    "assistant_memories",
    "reminders",
    "household_items",
    "profiles",
)

_DDL = (
    """
    ALTER TABLE canonical_nodes
        ADD COLUMN IF NOT EXISTS child_safe BOOLEAN NOT NULL DEFAULT false
    """,
    """
    UPDATE canonical_nodes SET child_safe = true WHERE origin = 'authored'
    """,
    """
    CREATE TABLE IF NOT EXISTS profiles (
        id              UUID PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        name            TEXT NOT NULL,
        kind            TEXT NOT NULL CHECK (kind IN ('adult', 'child')),
        pin_hash        TEXT NOT NULL,
        failed_attempts INT NOT NULL DEFAULT 0,
        locked_until    TIMESTAMPTZ,
        created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_profiles_name ON profiles (lower(name))
    """,
    """
    CREATE TABLE IF NOT EXISTS household_items (
        id         BIGSERIAL PRIMARY KEY,
        list_name  TEXT NOT NULL,
        text       TEXT NOT NULL,
        done       BOOLEAN NOT NULL DEFAULT false,
        added_by   UUID REFERENCES profiles(id) ON DELETE SET NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_items_list ON household_items (list_name, id)
    """,
    """
    CREATE TABLE IF NOT EXISTS reminders (
        id         BIGSERIAL PRIMARY KEY,
        user_id    UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        text       TEXT NOT NULL,
        kind       TEXT NOT NULL CHECK (kind IN ('timer', 'reminder')),
        due_at     TIMESTAMPTZ NOT NULL,
        repeat     TEXT NOT NULL DEFAULT 'none'
                   CHECK (repeat IN ('none', 'daily', 'weekdays', 'weekly')),
        timezone   TEXT NOT NULL,
        active     BOOLEAN NOT NULL DEFAULT true,
        announced_at TIMESTAMPTZ,  -- sent, not yet confirmed by a device
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_reminders_due ON reminders (user_id, due_at) WHERE active
    """,
    """
    CREATE TABLE IF NOT EXISTS assistant_memories (
        id         BIGSERIAL PRIMARY KEY,
        user_id    UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        fact       TEXT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_memories_user ON assistant_memories (user_id, id)
    """,
    """
    CREATE TABLE IF NOT EXISTS assistant_turns (
        id      BIGSERIAL PRIMARY KEY,
        user_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        role    TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
        text    TEXT NOT NULL,
        calls   JSONB NOT NULL DEFAULT '[]',
        ts      TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_turns_user ON assistant_turns (user_id, id DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS assistant_documents (
        id         BIGSERIAL PRIMARY KEY,
        user_id    UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
        title      TEXT NOT NULL,
        body       TEXT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_documents_user ON assistant_documents (user_id, id DESC)
    """,
)


def upgrade() -> None:
    for statement in _DDL:
        op.execute(statement)


def downgrade() -> None:
    for table in _TABLES:
        op.execute(f"DROP TABLE IF EXISTS {table}")
    op.execute("ALTER TABLE canonical_nodes DROP COLUMN IF EXISTS child_safe")
