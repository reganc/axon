"""brains.py — one round of a model that can call tools, two ways.

Both take the same neutral conversation and stream `str` (text) and `Call`
(a tool request), then `Usage`:

- `LocalBrain`: the shared model through Ollama's own /api/chat. Lane B of
  ~/apps/CLAUDE.md: `model: "default"`, `think: false`, no `num_ctx`.
- `ClaudeBrain`: the Messages API.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from ...config import Settings, get_settings


@dataclass(frozen=True)
class Call:
    id: str
    name: str
    args: dict


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    raw: Any = None  # the provider's own copy of the turn, to send back verbatim


@dataclass(frozen=True)
class Message:
    role: str  # "user" | "assistant" | "tool"
    text: str = ""
    calls: tuple[Call, ...] = ()
    call: Call | None = None  # for role="tool": the call this answers
    failed: bool = False
    raw: Any = field(default=None, compare=False)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    schema: dict


class Brain(Protocol):
    name: str

    def step(
        self,
        system: str,
        messages: list[Message],
        tools: list[ToolSpec],
        model: str | None,
        final: bool = False,  # answer now, no more tool calls
    ) -> AsyncIterator[str | Call | Usage]: ...


class LocalBrain:
    name = "local"

    def __init__(self, settings: Settings | None = None) -> None:
        self._s = settings or get_settings()
        self._http = httpx.AsyncClient(
            timeout=httpx.Timeout(self._s.llm_timeout_s, connect=5.0)
        )

    async def step(self, system, messages, tools, model=None, final=False):
        payload = {
            "model": self._s.llm_model,
            "stream": True,
            "think": False,
            "options": {"temperature": 0.3, "num_predict": 4096},
            "messages": [
                {"role": "system", "content": system},
                *(self._wire(m) for m in messages),
            ],
            "tools": [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.schema,
                    },
                }
                for t in ([] if final else tools)
            ],
        }
        url = f"{self._s.ollama_base_url.rstrip('/')}/api/chat"
        n = 0
        async with self._http.stream("POST", url, json=payload) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line:
                    continue
                data = json.loads(line)
                if data.get("error"):
                    raise RuntimeError("local model error")
                msg = data.get("message") or {}
                if msg.get("content"):
                    yield msg["content"]
                for c in msg.get("tool_calls") or []:
                    n += 1
                    fn = c.get("function") or {}
                    args = fn.get("arguments")
                    yield Call(
                        c.get("id") or f"call_{n}",
                        fn.get("name") or "",
                        args if isinstance(args, dict) else {},
                    )
                if data.get("done"):
                    yield Usage(
                        data.get("prompt_eval_count") or 0, data.get("eval_count") or 0
                    )

    async def aclose(self) -> None:
        await self._http.aclose()

    @staticmethod
    def _wire(m: Message) -> dict:
        if m.role == "tool":
            return {
                "role": "tool",
                "tool_name": m.call.name if m.call else "",
                "content": m.text,
            }
        out: dict = {"role": m.role, "content": m.text}
        if m.calls:
            out["tool_calls"] = [
                {"function": {"name": c.name, "arguments": c.args}} for c in m.calls
            ]
        return out


class ClaudeBrain:
    name = "claude"

    def __init__(self, settings: Settings | None = None, client: Any = None) -> None:
        self._s = settings or get_settings()
        if client is None:
            import anthropic

            client = anthropic.AsyncAnthropic(
                api_key=self._s.anthropic_api_key, timeout=90.0, max_retries=1
            )
        self._client = client

    async def step(self, system, messages, tools, model=None, final=False):
        model = model or self._s.model_assistant
        extra: dict = {}
        if "haiku" in model:
            # Haiku thinks by default, which a listener hears as a pause. Other
            # current models reject this field, so it is sent to Haiku only.
            extra["thinking"] = {"type": "disabled"}
        if tools:
            # Always declared: the API refuses a conversation that contains tool
            # calls without them. `final` only stops new ones.
            extra["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.schema}
                for t in tools
            ]
            if final:
                extra["tool_choice"] = {"type": "none"}
        async with self._client.messages.stream(
            model=model,
            max_tokens=16000,  # covers thinking on models that always think
            system=system,
            messages=self._wire(messages),
            **extra,
        ) as stream:
            async for text in stream.text_stream:
                yield text
            final = await stream.get_final_message()
        for block in final.content:
            if block.type == "tool_use":
                yield Call(block.id, block.name, dict(block.input or {}))
        yield Usage(final.usage.input_tokens, final.usage.output_tokens, final.content)

    async def aclose(self) -> None:
        await self._client.close()

    @staticmethod
    def _wire(messages: list[Message]) -> list[dict]:
        """Tool results go back as one user message; roles must alternate, so
        neighbours with the same role are merged."""
        out: list[dict] = []
        for m in messages:
            if m.role == "assistant":
                blocks = m.raw or [
                    *([{"type": "text", "text": m.text}] if m.text else []),
                    *(
                        {
                            "type": "tool_use",
                            "id": c.id,
                            "name": c.name,
                            "input": c.args,
                        }
                        for c in m.calls
                    ),
                ]
                role = "assistant"
            elif m.role == "tool":
                role = "user"
                blocks = [
                    {
                        "type": "tool_result",
                        "tool_use_id": m.call.id if m.call else "",
                        "content": m.text,
                        "is_error": m.failed,
                    }
                ]
            else:
                role, blocks = "user", [{"type": "text", "text": m.text}]
            if not blocks:
                continue
            if out and out[-1]["role"] == role:
                out[-1] = {"role": role, "content": [*out[-1]["content"], *blocks]}
            else:
                out.append({"role": role, "content": list(blocks)})
        # The API needs the conversation to open with the user.
        while out and out[0]["role"] == "assistant":
            out.pop(0)
        return out
