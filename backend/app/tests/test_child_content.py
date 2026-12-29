"""A child sees authored content and what children's sessions made, nothing else."""

from __future__ import annotations

import pytest

from app.cloud import child_session
from app.config import Settings, get_settings
from app.deps import auth
from app.ports import CandidateNode
from app.seams.companion.cache import dive_key

from .conftest import requires_db


def _candidate(body: str) -> CandidateNode:
    return CandidateNode(
        title="Zebra Private Topic", hook="h", body=body, origin="ai_generated"
    )


@pytest.fixture
def as_child():
    token = child_session.set(True)
    yield
    child_session.reset(token)


@requires_db
async def test_adult_content_is_hidden_until_a_child_session_rewrites_it(seeded, seams):
    made = await seams.ingestion.canonicalize(_candidate("adult text"))
    assert await seams.content.get_node_by_key(made.node.canonical_key)
    token = child_session.set(True)
    try:
        assert await seams.content.get_node_by_key(made.node.canonical_key) is None
        hits = await seams.library.search("adult text", k=50)
        assert hits and "Zebra Private Topic" not in {h.node.title for h in hits}
        assert all(n.origin == "authored" for n in await seams.content.list_nodes())
        again = await seams.ingestion.canonicalize(_candidate("child text"))
        assert (again.node.id, again.node.body) == (made.node.id, "child text")
        assert await seams.content.get_node_by_key(made.node.canonical_key)
    finally:
        child_session.reset(token)


@requires_db
async def test_the_http_api_applies_it(client, seeded, seams):
    made = await seams.ingestion.canonicalize(
        CandidateNode(
            title="Grown Up Matter", hook="q", body="z", origin="ai_generated"
        )
    )
    seen = {}
    for kind in ("adult", "child"):
        token = auth().issue_token(made.node.id, profile=kind)
        r = client.get(
            "/graph/nodes?limit=200", headers={"Authorization": f"Bearer {token}"}
        )
        seen[kind] = {n["title"] for n in r.json()}
    assert "Grown Up Matter" in seen["adult"]
    assert seen["child"] and "Grown Up Matter" not in seen["child"]


def test_dives_are_cached_separately(as_child):
    mine = dive_key("n", None, "c")
    child_session.set(False)
    assert dive_key("n", None, "c") != mine


def test_a_published_secret_is_never_used(monkeypatch):
    monkeypatch.setattr("app.config.Settings", lambda: Settings(jwt_secret="change-me"))
    get_settings.cache_clear()
    try:
        assert len(get_settings().jwt_secret) >= 32
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
