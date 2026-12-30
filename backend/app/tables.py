"""tables.py — SQLAlchemy Core mirror of artifacts/schema.sql.

The DDL in artifacts/schema.sql is authoritative (it is the alembic baseline and
the docker initdb script). These Core Table objects are a typed handle for the
seams to build queries against — they do not create or own the schema.
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Float,
    Integer,
    MetaData,
    Table,
    Text,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.sql.elements import ColumnElement

from .cloud import child_session

from pgvector.sqlalchemy import Vector

from .config import get_settings

metadata = MetaData()

_EMBED_DIM = get_settings().embed_dim

_uuid_pk = lambda: Column(  # noqa: E731 - tiny factory keeps the table defs readable
    "id",
    UUID(as_uuid=True),
    primary_key=True,
    server_default=text("uuid_generate_v4()"),
)

sources = Table(
    "sources",
    metadata,
    _uuid_pk(),
    Column("kind", Text, nullable=False),
    Column("title", Text, nullable=False),
    Column("uri", Text),
    Column("raw_content", Text),
    Column("ingested_at", TIMESTAMP(timezone=True), server_default=text("now()")),
)

canonical_nodes = Table(
    "canonical_nodes",
    metadata,
    _uuid_pk(),
    Column("canonical_key", Text, nullable=False, unique=True),
    Column("title", Text, nullable=False),
    Column("kind", Text, nullable=False, server_default=text("'concept'")),
    Column("hook", Text),
    Column("body", Text),
    Column("apply_prompt", Text),
    Column("recall_prompts", JSONB, nullable=False, server_default=text("'[]'")),
    Column("mastery_criteria", JSONB, nullable=False, server_default=text("'[]'")),
    Column("depth_level", Text),
    Column("embedding", Vector(_EMBED_DIM)),
    Column("origin", Text, nullable=False, server_default=text("'ai_generated'")),
    Column("locked", Boolean, nullable=False, server_default=text("false")),
    Column("source_ref", Text),
    Column("confidence", Float, nullable=False, server_default=text("0.5")),
    Column("version", Integer, nullable=False, server_default=text("1")),
    Column("quality_signals", JSONB, nullable=False, server_default=text("'{}'")),
    Column("attributes", JSONB, nullable=False, server_default=text("'{}'")),  # Phase 5
    Column("child_safe", Boolean, nullable=False, server_default=text("false")),
    Column("created_at", TIMESTAMP(timezone=True), server_default=text("now()")),
    Column("updated_at", TIMESTAMP(timezone=True), server_default=text("now()")),
)

edges = Table(
    "edges",
    metadata,
    _uuid_pk(),
    Column("src_node", UUID(as_uuid=True), nullable=False),
    Column("dst_node", UUID(as_uuid=True), nullable=False),
    Column("type", Text, nullable=False),
    Column("weight", Float, nullable=False, server_default=text("1.0")),
    Column("origin", Text, nullable=False, server_default=text("'authored'")),
    Column("created_at", TIMESTAMP(timezone=True), server_default=text("now()")),
)

spines = Table(
    "spines",
    metadata,
    _uuid_pk(),
    Column("title", Text, nullable=False),
    Column("subject", Text, nullable=False),
    Column("description", Text),
    Column("origin", Text, nullable=False, server_default=text("'authored'")),
    Column("node_sequence", JSONB, nullable=False, server_default=text("'[]'")),
    Column("source_ref", Text),
    Column("created_at", TIMESTAMP(timezone=True), server_default=text("now()")),
)

users = Table(
    "users",
    metadata,
    _uuid_pk(),
    Column("role", Text, nullable=False, server_default=text("'learner'")),
)

checkouts = Table(
    "checkouts",
    metadata,
    _uuid_pk(),
    Column("user_id", UUID(as_uuid=True), nullable=False),
    Column("spine_id", UUID(as_uuid=True)),
    Column("subject", Text),
    Column("companion_memory", JSONB, nullable=False, server_default=text("'{}'")),
    Column("status", Text, nullable=False, server_default=text("'active'")),
    Column("created_at", TIMESTAMP(timezone=True), server_default=text("now()")),
)

node_states = Table(
    "node_states",
    metadata,
    Column("checkout_id", UUID(as_uuid=True), primary_key=True),
    Column("node_id", UUID(as_uuid=True), primary_key=True),
    Column("mastery", Float, nullable=False, server_default=text("0.0")),
    Column("explained_back", Boolean, nullable=False, server_default=text("false")),
    Column("confusion_count", Integer, nullable=False, server_default=text("0")),
    Column("last_seen", TIMESTAMP(timezone=True)),
    Column("next_review_at", TIMESTAMP(timezone=True)),
    Column("learner_notes", Text),
)

# interaction_events has no primary key in the schema (it becomes a Timescale
# hypertable on ts). Core tolerates a PK-less table; Phase 1 does not write here.
interaction_events = Table(
    "interaction_events",
    metadata,
    Column("ts", TIMESTAMP(timezone=True), server_default=text("now()")),
    Column("checkout_id", UUID(as_uuid=True), nullable=False),
    Column("node_id", UUID(as_uuid=True)),
    Column("event_type", Text, nullable=False),
    Column("payload", JSONB, nullable=False, server_default=text("'{}'")),
)

# conversation_events — durable per-checkout transcript + canvas log, replayed on
# load so a session survives the browser tab / a new device.
conversation_events = Table(
    "conversation_events",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("checkout_id", UUID(as_uuid=True), nullable=False),
    Column(
        "ts", TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")
    ),
    Column("type", Text, nullable=False),
    Column("data", JSONB, nullable=False, server_default=text("'{}'")),
)

# usage_events — the cost ledger (Phase: cost control). Every cloud LLM call is
# metered here so budgets can be enforced and spend audited.
usage_events = Table(
    "usage_events",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column(
        "ts", TIMESTAMP(timezone=True), nullable=False, server_default=text("now()")
    ),
    Column("task", Text, nullable=False),
    Column("role", Text, nullable=False),
    Column("tier", Text, nullable=False),
    Column("model", Text),
    Column("input_tokens", Integer, nullable=False, server_default=text("0")),
    Column("cached_input_tokens", Integer, nullable=False, server_default=text("0")),
    Column("output_tokens", Integer, nullable=False, server_default=text("0")),
    Column("cost_usd", Float, nullable=False, server_default=text("0")),
    Column("checkout_id", UUID(as_uuid=True)),
    Column("user_id", UUID(as_uuid=True)),
)


def _ts(name: str, **kw) -> Column:
    return Column(name, TIMESTAMP(timezone=True), **kw)


def _serial() -> Column:
    return Column("id", BigInteger, primary_key=True, autoincrement=True)


# The assistant (specs/07).
profiles = Table(
    "profiles",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("name", Text, nullable=False),
    Column("kind", Text, nullable=False),
    Column("pin_hash", Text, nullable=False),
    Column("failed_attempts", Integer, nullable=False, server_default=text("0")),
    _ts("locked_until"),
    Column("phone_alerts", Boolean, nullable=False, server_default=text("false")),
    _ts("created_at", server_default=text("now()")),
)

phone_messages = Table(
    "phone_messages",
    metadata,
    _serial(),
    Column("user_id", UUID(as_uuid=True), nullable=False),
    Column("text", Text, nullable=False),
    Column("attempts", Integer, nullable=False, server_default=text("0")),
    _ts("try_after", nullable=False, server_default=text("now()")),
    _ts("created_at", server_default=text("now()")),
)

household_items = Table(
    "household_items",
    metadata,
    _serial(),
    Column("list_name", Text, nullable=False),
    Column("text", Text, nullable=False),
    Column("done", Boolean, nullable=False, server_default=text("false")),
    Column("added_by", UUID(as_uuid=True)),
    _ts("created_at", server_default=text("now()")),
)

reminders = Table(
    "reminders",
    metadata,
    _serial(),
    Column("user_id", UUID(as_uuid=True), nullable=False),
    Column("text", Text, nullable=False),
    Column("kind", Text, nullable=False),
    _ts("due_at", nullable=False),
    Column("repeat", Text, nullable=False, server_default=text("'none'")),
    Column("timezone", Text, nullable=False),
    Column("active", Boolean, nullable=False, server_default=text("true")),
    _ts("announced_at"),
    _ts("created_at", server_default=text("now()")),
)

assistant_memories = Table(
    "assistant_memories",
    metadata,
    _serial(),
    Column("user_id", UUID(as_uuid=True), nullable=False),
    Column("fact", Text, nullable=False),
    _ts("created_at", server_default=text("now()")),
)

assistant_turns = Table(
    "assistant_turns",
    metadata,
    _serial(),
    Column("user_id", UUID(as_uuid=True), nullable=False),
    Column("role", Text, nullable=False),
    Column("text", Text, nullable=False),
    # Tools this answer used: [{name, args, result, ok}]
    Column("calls", JSONB, nullable=False, server_default=text("'[]'")),
    _ts("ts", server_default=text("now()")),
)

assistant_documents = Table(
    "assistant_documents",
    metadata,
    _serial(),
    Column("user_id", UUID(as_uuid=True), nullable=False),
    Column("title", Text, nullable=False),
    Column("body", Text, nullable=False),
    _ts("created_at", server_default=text("now()")),
    _ts("updated_at", server_default=text("now()")),
)


def visible() -> ColumnElement[bool]:
    """Which nodes the current caller may see. A child sees authored content and
    what children's own sessions made (always by Claude); an adult's lessons are
    written by an unfiltered model and may hold private talk."""
    return canonical_nodes.c.child_safe if child_session.get() else true()


__all__ = [
    "visible",
    "profiles",
    "household_items",
    "reminders",
    "phone_messages",
    "assistant_memories",
    "assistant_turns",
    "assistant_documents",
    "metadata",
    "sources",
    "canonical_nodes",
    "edges",
    "spines",
    "users",
    "checkouts",
    "node_states",
    "interaction_events",
    "conversation_events",
    "usage_events",
]
