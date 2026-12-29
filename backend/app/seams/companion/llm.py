"""LLM gateway (LLMPort) — routes by tier and degrades gracefully.

- tier="fast"   -> the centralized llm-app gateway (OpenAI-compatible chat, model
  alias `default`) — narration, quick adaptations, drafts.
- tier="reason" -> the Anthropic API (planning, grounding); falls back to the fast
  gateway when no Anthropic key is configured (AXON_LLM_REASON_FALLBACK_TO_FAST).
- embed         -> the Phase-1 embedder (the box's Ollama nomic-embed-text, 768-d).

A failing cloud call falls back to the local gateway, and only then to a
deterministic `FakeLLM`, so a turn never hard-crashes on a flaky model host. A
child's session has no fallback at all: see app/cloud.py. Tests inject a
`FakeLLM` with a scripted handler for fully deterministic companion behaviour.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator, Callable

import httpx

from ...cloud import CHILD_UNAVAILABLE, CloudHealth, ModelUnavailable, child_session
from ...config import Settings, get_settings
from ...cost import CostController, Routed, TaskKind, estimate_tokens
from ...embeddings import Embedder, build_embedder
from ...ports import Msg, Tier

log = logging.getLogger("axon.llm")


def _as_local(routed: Routed | None) -> Routed | None:
    return None if routed is None else Routed(tier="local", model=None)


def _as_dicts(msgs: list[Msg]) -> list[dict]:
    return [{"role": m.role, "content": m.content} for m in msgs]


def _sse_delta(data: str) -> str | None:
    """Parse one SSE `data:` payload into a content delta, or None when the line
    isn't a well-formed delta. The gateway interleaves non-delta lines (RAG/search
    metadata, usage) into the stream; those must be skipped, not fatal."""
    try:
        choices = json.loads(data).get("choices") or []
        return choices[0].get("delta", {}).get("content")
    except (json.JSONDecodeError, AttributeError, IndexError, KeyError):
        return None


class GatewayChat:
    """The fast/local tier: the centralized llm-app gateway, OpenAI-compatible
    (`POST {base}/chat/completions`, Bearer auth, model alias `default`). Every
    app on this host shares it — we never hardcode a concrete local model."""

    def __init__(
        self, base_url: str, api_key: str, model: str, timeout: float = 120.0
    ) -> None:
        self.url = f"{base_url.rstrip('/')}/chat/completions"
        self.headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.model = model
        self.timeout = timeout
        # One pooled client for the backend's lifetime (the gateway is a
        # process-wide singleton via deps) — no connection setup per call.
        self._client = httpx.AsyncClient(timeout=timeout)

    async def complete(self, msgs: list[Msg], *, model: str | None = None) -> str:
        # `model` is accepted for a uniform backend interface but ignored: the
        # gateway resolves the shared `default` alias server-side and never
        # exposes per-request model choice (see apps/CLAUDE.md).
        resp = await self._client.post(
            self.url,
            headers=self.headers,
            json={
                "model": self.model,
                "messages": _as_dicts(msgs),
                "stream": False,
            },
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"]

    async def stream(
        self, msgs: list[Msg], *, model: str | None = None, raw: bool = False
    ) -> AsyncIterator[str]:
        # raw=True is the gateway's per-request opt-out of web-search/RAG
        # injection: ~13s faster to first token (measured) and no citation
        # markers in the prose. Used by the talk streams, whose content is
        # already grounded; never by agents that *need* the search lane.
        payload: dict = {
            "model": self.model,
            "messages": _as_dicts(msgs),
            "stream": True,
        }
        if raw:
            payload["raw"] = True
        async with self._client.stream(
            "POST",
            self.url,
            headers=self.headers,
            json=payload,
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data = line[len("data:") :].strip()
                if data == "[DONE]":
                    break
                delta = _sse_delta(data)
                if delta:
                    yield delta


class AnthropicChat:
    def __init__(self, api_key: str, model: str, max_tokens: int = 1024) -> None:
        import anthropic

        self._client = anthropic.AsyncAnthropic(api_key=api_key)
        self._not_given = anthropic.NOT_GIVEN
        self.model = model
        self.max_tokens = max_tokens

    def _split(self, msgs: list[Msg]):
        system = "\n".join(m.content for m in msgs if m.role == "system")
        rest = [
            {"role": m.role, "content": m.content} for m in msgs if m.role != "system"
        ]
        return (system or self._not_given), rest

    async def complete(self, msgs: list[Msg], *, model: str | None = None) -> str:
        system, rest = self._split(msgs)
        resp = await self._client.messages.create(
            model=model or self.model,
            max_tokens=self.max_tokens,
            system=system,
            messages=rest,
        )
        return "".join(b.text for b in resp.content if b.type == "text")

    async def stream(
        self, msgs: list[Msg], *, model: str | None = None, raw: bool = False
    ) -> AsyncIterator[str]:
        # `raw` is a gateway concept; the Anthropic lane has no injection.
        system, rest = self._split(msgs)
        async with self._client.messages.stream(
            model=model or self.model,
            max_tokens=self.max_tokens,
            system=system,
            messages=rest,
        ) as stream:
            async for text in stream.text_stream:
                yield text


class FakeLLM:
    """Deterministic backend. `handler(msgs) -> str` lets tests script replies by
    inspecting the prompt (agents tag prompts with `TASK: <name>`)."""

    def __init__(self, handler: Callable[[list[Msg]], str] | None = None) -> None:
        # Heard by a person only when no model at all answers, so it says so.
        self._handler = handler or (
            lambda _msgs: "I can't reach my language model right now."
        )

    async def complete(self, msgs: list[Msg], *, model: str | None = None) -> str:
        return self._handler(msgs)

    async def stream(
        self, msgs: list[Msg], *, model: str | None = None, raw: bool = False
    ) -> AsyncIterator[str]:
        for word in self._handler(msgs).split(" "):
            yield word + " "


class LLMGateway:
    """The LLMPort the companion depends on."""

    def __init__(
        self,
        settings: Settings | None = None,
        embedder: Embedder | None = None,
        *,
        fast: GatewayChat | None = None,
        anthropic_chat: AnthropicChat | None = None,
        fake: FakeLLM | None = None,
        controller: CostController | None = None,
        role: str = "companion",
        health: CloudHealth | None = None,
    ) -> None:
        s = settings or get_settings()
        self._s = s
        self._controller = controller
        self._role = role
        self._health = health
        self._embedder = embedder or build_embedder(s)
        self._fake = fake or FakeLLM()
        # fast/local tier = the centralized llm-app gateway
        self._fast = fast or (
            GatewayChat(s.llm_base_url, s.llm_api_key, s.llm_model, s.llm_timeout_s)
            if s.llm_base_url
            else None
        )
        if anthropic_chat is not None:
            self._anthropic = anthropic_chat
        elif s.anthropic_api_key and s.anthropic_model:
            self._anthropic = AnthropicChat(
                s.anthropic_api_key, s.anthropic_model, s.anthropic_max_tokens
            )
        else:
            self._anthropic = None

    @classmethod
    def scripted(
        cls, handler, embedder: Embedder, settings: Settings | None = None
    ) -> LLMGateway:
        """A gateway whose chat is a scripted FakeLLM (no live model) but whose
        `embed` uses the given real embedder. For deterministic companion tests."""
        gw = cls(settings, embedder, fake=FakeLLM(handler))
        gw._fast = None
        gw._anthropic = None
        return gw

    async def _cloud_up(self) -> bool:
        if self._anthropic is None:
            return False
        return self._health is None or await self._health.available()

    async def _plan(
        self,
        tier: Tier,
        *,
        task: TaskKind | None,
        confidence: float | None,
        checkout_id,
        user_id,
        streaming: bool,
    ) -> tuple[list[tuple[object, str | None]], Routed | None]:
        """Backends to try in order as (backend, model), and what to meter if the
        first (cloud) one answers."""
        cloud = await self._cloud_up()
        routed: Routed | None = None
        if task is not None and self._controller is not None:
            routed = await self._controller.route(
                task, confidence=confidence, user_id=user_id, checkout_id=checkout_id
            )

        if child_session.get():
            if not cloud:
                raise ModelUnavailable(CHILD_UNAVAILABLE)
            if routed is None or routed.tier == "local":
                # Local by policy, or because the budget is spent. Only the first
                # may move to the cloud; asking about a cloud-only task tells which.
                if self._controller is not None:
                    budget = await self._controller.route(
                        "assistant_child", user_id=user_id, checkout_id=checkout_id
                    )
                    if budget.tier == "local":
                        raise ModelUnavailable(CHILD_UNAVAILABLE)
                routed = Routed(tier="cloud", model=self._s.model_cheap)
            return [(self._anthropic, routed.model)], routed

        if routed is not None:
            use_cloud, model = routed.tier == "cloud", routed.model
        elif tier == "reason":
            use_cloud, model = True, None
        else:
            # An unnamed fast stream honours fast_tier (narration).
            use_cloud = streaming and self._s.fast_tier == "cloud"
            model = self._s.model_cheap

        order: list[tuple[object, str | None]] = []
        if use_cloud and cloud:
            order.append((self._anthropic, model))
        else:
            routed = None if streaming else _as_local(routed)
        reason_only = tier == "reason" and task is None
        if self._fast is not None and (
            not reason_only or self._s.llm_reason_fallback_to_fast
        ):
            order.append((self._fast, None))
        order.append((self._fake, None))
        return order, routed

    def _failed(self, backend: object, exc: Exception) -> None:
        log.warning(
            "llm call failed on %s (%s)", type(backend).__name__, type(exc).__name__
        )
        if backend is self._anthropic and self._health is not None:
            self._health.failed(exc)

    async def complete(
        self,
        msgs: list[Msg],
        tier: Tier,
        *,
        task: TaskKind | None = None,
        confidence: float | None = None,
        checkout_id=None,
        user_id=None,
    ) -> str:
        # Cost control: with a task and a controller, the controller decides local
        # vs cloud (local when over budget) and the call is metered. Otherwise the
        # raw tier decides.
        order, routed = await self._plan(
            tier,
            task=task,
            confidence=confidence,
            checkout_id=checkout_id,
            user_id=user_id,
            streaming=False,
        )
        result: str | None = None
        for backend, model in order:
            try:
                result = await backend.complete(msgs, model=model)
                break
            except Exception as exc:  # noqa: BLE001 - degrade, never crash a turn
                self._failed(backend, exc)
                routed = _as_local(routed)  # the cloud didn't serve this
        if result is None:
            raise ModelUnavailable(CHILD_UNAVAILABLE)
        await self._meter(task, routed, msgs, len(result), checkout_id, user_id)
        return result

    async def stream(
        self,
        msgs: list[Msg],
        tier: Tier,
        *,
        raw: bool = False,
        task: TaskKind | None = None,
        checkout_id=None,
        user_id=None,
    ) -> AsyncIterator[str]:
        order, routed = await self._plan(
            tier,
            task=task,
            confidence=None,
            checkout_id=checkout_id,
            user_id=user_id,
            streaming=True,
        )
        out_chars = 0
        for backend, model in order:
            try:
                async for chunk in backend.stream(msgs, model=model, raw=raw):
                    out_chars += len(chunk)
                    yield chunk
                break
            except Exception as exc:  # noqa: BLE001
                self._failed(backend, exc)
                if out_chars:
                    break  # part of the answer is already spoken; don't start over
                routed = None
        else:
            raise ModelUnavailable(CHILD_UNAVAILABLE)
        await self._meter(task, routed, msgs, out_chars, checkout_id, user_id)

    async def _meter(
        self, task, routed: Routed | None, msgs, out_chars: int, checkout_id, user_id
    ) -> None:
        if routed is None or self._controller is None:
            return
        await self._controller.record(
            task=task or "narration",
            role=self._role,
            routed=routed,
            input_tokens=sum(estimate_tokens(m.content) for m in msgs),
            cached_input_tokens=0,
            output_tokens=max(1, out_chars // 4),
            checkout_id=checkout_id,
            user_id=user_id,
        )

    async def embed(self, text: str) -> list[float]:
        return await self._embedder.embed(text)
