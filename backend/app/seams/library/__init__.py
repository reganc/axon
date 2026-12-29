"""library seam — semantic search, coverage, checkout + overlay.

Phase 1. Search is pgvector cosine over `canonical_nodes.embedding`. A checkout
instantiates a per-learner overlay: a `checkouts` row plus lazily-materialized
`node_states` (mastery 0) for the spine's nodes. Free-roam checkout (no spine) is
allowed and materializes nothing.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ...cloud import child_session
from ...embeddings import Embedder
from ...errors import NotFoundError
from ...ports import (
    Checkout,
    CheckoutSummary,
    ConversationEvent,
    Coverage,
    Facets,
    FacetGroup,
    FacetValue,
    Node,
    NodeState,
    ScoredNode,
)
from ...tables import (
    canonical_nodes,
    checkouts,
    conversation_events,
    node_states,
    spines,
    users,
    visible,
)
from ..content import _NODE_COLS, _row_to_node

# Stream-event types worth persisting for session replay (canvas + transcript).
# `discuss` carries the learner's own turns: persisting them replays both sides
# of a card chat (the StreamEvent contract) AND lets the companion mine live
# dialogue back into the graph. Transient control events (status/done) aren't
# stored.
_REPLAYABLE = {"say", "ask", "discuss", "node.create", "node.update", "edge.create"}

# Cold-start home screen surfaces these anchor kinds (Phase 5 §5/§6).
ENTRY_POINT_KINDS = ("question", "person")


class Library:
    def __init__(
        self, sessionmaker: async_sessionmaker[AsyncSession], embedder: Embedder
    ) -> None:
        self._sm = sessionmaker
        self._embed = embedder

    async def facets(self) -> Facets:
        """A browse hierarchy derived *live* from the graph (Phase 5 §8) — a view,
        not a stored tree. Dimensions: type (kind), origin, subject (from spines),
        and an embedding-clustered theme (each node grouped under its nearest
        `person` hub). Counts change as the graph grows, proving it's a lens."""
        seen = "child_safe" if child_session.get() else "TRUE"  # see tables.visible
        async with self._sm() as session:
            total = (
                await session.execute(
                    text(f"SELECT count(*) FROM canonical_nodes WHERE {seen}")
                )
            ).scalar() or 0

            type_rows = (
                await session.execute(
                    text(
                        "SELECT kind, count(*) n, (array_agg(title ORDER BY title))[1:3] s "
                        f"FROM canonical_nodes WHERE {seen} GROUP BY kind ORDER BY n DESC"
                    )
                )
            ).all()
            origin_rows = (
                await session.execute(
                    text(
                        "SELECT origin, count(*) n, (array_agg(title ORDER BY title))[1:3] s "
                        f"FROM canonical_nodes WHERE {seen} GROUP BY origin ORDER BY n DESC"
                    )
                )
            ).all()
            subject_rows = (
                await session.execute(
                    text(
                        "SELECT s.subject, count(DISTINCT nid) n "
                        "FROM spines s, jsonb_array_elements_text(s.node_sequence) nid "
                        "GROUP BY s.subject ORDER BY n DESC"
                    )
                )
            ).all()
            # theme = cluster every non-person node under its nearest person hub
            theme_rows = (
                await session.execute(
                    text(
                        f"""
                        WITH hubs AS (
                            SELECT id, title, embedding FROM canonical_nodes
                            WHERE kind = 'person' AND embedding IS NOT NULL AND {seen}
                        )
                        SELECT h.title label, count(*) n
                        FROM canonical_nodes c
                        JOIN LATERAL (
                            SELECT title FROM hubs ORDER BY hubs.embedding <=> c.embedding LIMIT 1
                        ) h ON TRUE
                        WHERE c.embedding IS NOT NULL AND c.kind <> 'person' AND {seen}
                        GROUP BY h.title ORDER BY n DESC
                        """
                    )
                )
            ).all()

        def vals(rows, with_samples=True):
            out = []
            for r in rows:
                m = r._mapping
                out.append(
                    FacetValue(
                        label=str(m[list(m.keys())[0]]),
                        node_count=int(m["n"]),
                        sample_titles=list(m["s"]) if with_samples and "s" in m else [],
                    )
                )
            return out

        groups = [
            FacetGroup(dimension="type", values=vals(type_rows)),
            FacetGroup(dimension="origin", values=vals(origin_rows)),
            FacetGroup(
                dimension="subject", values=vals(subject_rows, with_samples=False)
            ),
            FacetGroup(dimension="theme", values=vals(theme_rows, with_samples=False)),
        ]
        return Facets(node_total=int(total), groups=groups)

    async def entry_points(self, limit: int = 24) -> list[Node]:
        """Curiosity anchors for cold-start: question + person nodes. These seed
        generation (a question opens an answer-subgraph; a person anchors one)
        rather than serving content."""
        async with self._sm() as session:
            rows = (
                await session.execute(
                    select(*_NODE_COLS)
                    .where(canonical_nodes.c.kind.in_(ENTRY_POINT_KINDS), visible())
                    .order_by(canonical_nodes.c.kind, canonical_nodes.c.title)
                    .limit(limit)
                )
            ).all()
        return [_row_to_node(r) for r in rows]

    async def search(
        self, query: str, k: int = 10, kinds: list[str] | None = None
    ) -> list[ScoredNode]:
        qvec = await self._embed.embed(query)
        distance = canonical_nodes.c.embedding.cosine_distance(qvec).label("distance")
        stmt = select(*_NODE_COLS, distance).where(
            canonical_nodes.c.embedding.is_not(None), visible()
        )
        if kinds:
            stmt = stmt.where(canonical_nodes.c.kind.in_(kinds))  # Phase 5: type-aware
        stmt = stmt.order_by(distance).limit(k)
        async with self._sm() as session:
            rows = (await session.execute(stmt)).all()
        # cosine distance in [0, 2]; similarity score = 1 - distance, clamped to [0, 1]
        return [
            ScoredNode(
                node=_row_to_node(r),
                score=max(0.0, 1.0 - float(r._mapping["distance"])),
            )
            for r in rows
        ]

    async def coverage(self, subject: str) -> Coverage:
        """What the library already holds for a subject (the spines' nodes). Gap
        detection is the Phase-2 Planner's job; Phase 1 reports `have`, no gaps."""
        async with self._sm() as session:
            rows = (
                await session.execute(
                    select(spines.c.node_sequence).where(spines.c.subject == subject)
                )
            ).all()
        have: list[UUID] = []
        seen: set[UUID] = set()
        for r in rows:
            for nid in r._mapping[spines.c.node_sequence]:
                u = UUID(nid)
                if u not in seen:
                    seen.add(u)
                    have.append(u)
        return Coverage(subject=subject, have=have, gaps=[])

    async def checkout(
        self, user_id: UUID, spine_id: UUID | None, subject: str | None
    ) -> Checkout:
        uid = UUID(str(user_id))
        sid = UUID(str(spine_id)) if spine_id else None
        async with self._sm() as session, session.begin():
            # ensure the user exists (dev: tokens may be issued for fresh ids)
            await session.execute(
                pg_insert(users)
                .values(id=uid)
                .on_conflict_do_nothing(index_elements=["id"])
            )

            seq: list[str] = []
            if sid is not None:
                spine = (
                    await session.execute(
                        select(spines.c.node_sequence).where(spines.c.id == sid)
                    )
                ).first()
                if spine is None:
                    raise NotFoundError(f"spine {sid} not found")
                seq = spine._mapping[spines.c.node_sequence]

            co = (
                await session.execute(
                    checkouts.insert()
                    .values(user_id=uid, spine_id=sid, subject=subject)
                    .returning(
                        checkouts.c.id,
                        checkouts.c.user_id,
                        checkouts.c.spine_id,
                        checkouts.c.subject,
                    )
                )
            ).first()
            checkout_id = co._mapping[checkouts.c.id]

            if seq:
                await session.execute(
                    pg_insert(node_states)
                    .values(
                        [{"checkout_id": checkout_id, "node_id": UUID(n)} for n in seq]
                    )
                    .on_conflict_do_nothing(index_elements=["checkout_id", "node_id"])
                )

            return Checkout(
                id=checkout_id,
                user_id=co._mapping[checkouts.c.user_id],
                spine_id=co._mapping[checkouts.c.spine_id],
                subject=co._mapping[checkouts.c.subject],
            )

    async def merge_companion_memory(self, checkout_id: UUID, patch: dict) -> None:
        """Shallow-merge into checkouts.companion_memory (the Tutor's memory of
        this learner for this subject)."""
        cid = UUID(str(checkout_id))
        async with self._sm() as session, session.begin():
            row = (
                await session.execute(
                    select(checkouts.c.companion_memory).where(checkouts.c.id == cid)
                )
            ).first()
            if row is None:
                return
            memory = dict(row._mapping[checkouts.c.companion_memory] or {})
            memory.update(patch)
            await session.execute(
                checkouts.update()
                .where(checkouts.c.id == cid)
                .values(companion_memory=memory)
            )

    async def read_companion_memory(self, checkout_id: UUID) -> dict:
        """The Tutor's stored memory for a checkout (empty dict if none). Read side
        of merge_companion_memory — used for the live-mining watermark."""
        async with self._sm() as session:
            row = (
                await session.execute(
                    select(checkouts.c.companion_memory).where(
                        checkouts.c.id == UUID(str(checkout_id))
                    )
                )
            ).first()
        return dict(row._mapping[checkouts.c.companion_memory] or {}) if row else {}

    async def checkout_owner(self, checkout_id: UUID) -> UUID | None:
        """Owner of a checkout, for `checkout:read:self` enforcement at the router."""
        async with self._sm() as session:
            row = (
                await session.execute(
                    select(checkouts.c.user_id).where(
                        checkouts.c.id == UUID(str(checkout_id))
                    )
                )
            ).first()
        return row._mapping[checkouts.c.user_id] if row else None

    # -- durable conversation log (session replay) ----------------------------

    async def record_event(self, checkout_id: UUID, type_: str, data: dict) -> None:
        """Append a companion stream event to the durable log (replayable types
        only) so the session survives the browser tab."""
        if type_ not in _REPLAYABLE:
            return
        async with self._sm() as session, session.begin():
            await session.execute(
                conversation_events.insert().values(
                    checkout_id=UUID(str(checkout_id)), type=type_, data=data
                )
            )

    async def get_conversation(self, checkout_id: UUID) -> list[ConversationEvent]:
        """The stored event stream for a checkout, in order — replayed on load to
        rebuild the canvas + transcript."""
        async with self._sm() as session:
            rows = (
                await session.execute(
                    select(conversation_events.c.type, conversation_events.c.data)
                    .where(conversation_events.c.checkout_id == UUID(str(checkout_id)))
                    .order_by(conversation_events.c.id)
                )
            ).all()
        return [
            ConversationEvent(
                type=r._mapping[conversation_events.c.type],
                data=r._mapping[conversation_events.c.data] or {},
            )
            for r in rows
        ]

    async def list_checkouts(self, user_id: UUID) -> list[CheckoutSummary]:
        """A learner's sessions, most-recently-active first — for the home screen."""
        rows = await self._exec_summary(UUID(str(user_id)))
        return [
            CheckoutSummary(
                id=m["id"],
                subject=m["subject"],
                spine_id=m["spine_id"],
                spine_title=m["spine_title"],
                created_at=m["created_at"],
                last_activity=m["last_activity"],
                message_count=int(m["message_count"] or 0),
            )
            for m in rows
        ]

    async def _exec_summary(self, user_id: UUID):
        stmt = text(
            """
            SELECT c.id, c.subject, c.spine_id, s.title AS spine_title, c.created_at,
                   ce.last_activity,
                   COALESCE(ce.say_count, 0) AS message_count
            FROM checkouts c
            LEFT JOIN spines s ON s.id = c.spine_id
            LEFT JOIN LATERAL (
                SELECT max(ts) AS last_activity,
                       count(*) FILTER (WHERE type = 'say') AS say_count
                FROM conversation_events WHERE checkout_id = c.id
            ) ce ON TRUE
            WHERE c.user_id = :u
            ORDER BY COALESCE(ce.last_activity, c.created_at) DESC
            LIMIT 50
            """
        )
        async with self._sm() as session:
            result = await session.execute(stmt, {"u": user_id})
            return [r._mapping for r in result.all()]

    async def overlay_state(self, checkout_id: UUID) -> list[NodeState]:
        cid = UUID(str(checkout_id))
        async with self._sm() as session:
            rows = (
                await session.execute(
                    select(
                        node_states.c.checkout_id,
                        node_states.c.node_id,
                        node_states.c.mastery,
                        node_states.c.next_review_at,
                        node_states.c.learner_notes,
                    ).where(node_states.c.checkout_id == cid)
                )
            ).all()
        return [
            NodeState(
                checkout_id=r._mapping[node_states.c.checkout_id],
                node_id=r._mapping[node_states.c.node_id],
                mastery=r._mapping[node_states.c.mastery],
                next_review_at=r._mapping[node_states.c.next_review_at],
                learner_notes=r._mapping[node_states.c.learner_notes],
            )
            for r in rows
        ]


# Back-compat alias for deps.py during the stub→real swap.
StubLibrary = Library
