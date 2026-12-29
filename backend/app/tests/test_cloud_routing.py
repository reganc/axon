"""Which model answers: a dead Claude key falls back to the local model, and a
child's words never reach the local model at all."""

from __future__ import annotations

import pytest

from app.cloud import CloudHealth, ModelUnavailable, child_session
from app.config import Settings
from app.cost import Routed
from app.ports import Msg
from app.seams.companion.llm import FakeLLM, LLMGateway

ASK = [Msg(role="user", content="hi")]


class _Broken(FakeLLM):
    calls = 0

    async def complete(self, msgs, *, model=None):
        self.calls += 1
        raise RuntimeError("401")

    async def stream(self, msgs, *, model=None, raw=False):
        self.calls += 1
        raise RuntimeError("401")
        yield ""  # pragma: no cover


class _Costs:
    def __init__(self, over_budget: bool = False) -> None:
        self.over_budget = over_budget
        self.recorded: list[Routed] = []

    async def route(self, task, **_kw) -> Routed:
        if self.over_budget or task == "draft":
            return Routed(tier="local")
        return Routed(tier="cloud", model="m")

    async def record(self, *, routed, **_kw) -> float:
        self.recorded.append(routed)
        return 0.0


def _gateway(cloud, *, key="k", probe_ok=True, costs=None, **settings) -> LLMGateway:
    s = Settings(_env_file=None, anthropic_api_key=key, **settings)

    async def probe():
        if not probe_ok:
            raise RuntimeError("401")

    return LLMGateway(
        s,
        embedder=object(),
        fast=FakeLLM(lambda _m: "LOCAL"),
        anthropic_chat=cloud,
        fake=FakeLLM(lambda _m: "FAKE"),
        health=CloudHealth(s, probe=probe),
        controller=costs,
    )


async def _text(stream) -> str:
    return "".join([c async for c in stream]).strip()


@pytest.fixture
def child():
    token = child_session.set(True)
    yield
    child_session.reset(token)


async def test_rejected_key_uses_the_local_model_without_trying_the_cloud():
    cloud = _Broken()
    gw = _gateway(cloud, probe_ok=False, fast_tier="cloud")
    assert await _text(gw.stream(ASK, "fast")) == "LOCAL"
    assert await gw.complete(ASK, "reason") == "LOCAL"
    assert cloud.calls == 0


async def test_failing_cloud_call_falls_back_and_is_not_billed():
    cloud, costs = _Broken(), _Costs()
    gw = _gateway(cloud, costs=costs)
    assert await gw.complete(ASK, "reason", task="plan") == "LOCAL"
    assert [r.tier for r in costs.recorded] == ["local"]
    # and the failure is remembered, so the next call doesn't try again
    assert await gw.complete(ASK, "reason", task="plan") == "LOCAL"
    assert cloud.calls == 1


async def test_child_is_answered_by_claude_even_for_local_tasks(child):
    costs = _Costs()
    gw = _gateway(FakeLLM(lambda _m: "CLAUDE"), costs=costs)
    assert await gw.complete(ASK, "fast", task="draft") == "CLAUDE"
    assert await _text(gw.stream(ASK, "fast", raw=True)) == "CLAUDE"
    assert {r.tier for r in costs.recorded} == {"cloud"}


@pytest.mark.parametrize(
    "kwargs",
    [
        {"probe_ok": False},
        {"key": ""},
        {"costs": _Costs(over_budget=True)},
    ],
)
async def test_child_gets_no_model_rather_than_the_local_one(child, kwargs):
    gw = _gateway(FakeLLM(lambda _m: "CLAUDE"), **kwargs)
    with pytest.raises(ModelUnavailable):
        await gw.complete(ASK, "fast", task="draft")
    with pytest.raises(ModelUnavailable):
        await _text(gw.stream(ASK, "fast"))


async def test_child_is_not_handed_over_when_claude_fails_mid_call(child):
    gw = _gateway(_Broken(), costs=_Costs())
    with pytest.raises(ModelUnavailable):
        await gw.complete(ASK, "reason", task="plan")
    gw = _gateway(_Broken(), costs=_Costs())
    with pytest.raises(ModelUnavailable):
        await _text(gw.stream(ASK, "fast"))


async def test_health_is_cached_and_rechecked():
    calls = 0

    async def probe():
        nonlocal calls
        calls += 1

    s = Settings(_env_file=None, anthropic_api_key="k", cloud_probe_down_s=0)
    health = CloudHealth(s, probe=probe)
    assert await health.available() and await health.available()
    assert calls == 1
    health.failed(RuntimeError())  # down for 0 s, so the next question probes again
    assert await health.available()
    assert calls == 2


async def test_a_malformed_request_does_not_take_claude_down():
    async def probe():
        pass

    class BadRequest(Exception):
        status_code = 400

    health = CloudHealth(Settings(_env_file=None, anthropic_api_key="k"), probe=probe)
    assert await health.available()
    health.failed(BadRequest())
    assert health._ok is True
