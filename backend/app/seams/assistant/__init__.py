"""assistant seam — Jarvis outside a lesson (specs/07).

One spoken request is one `run_turn`: the model may call tools for a few rounds,
sentences are yielded as soon as they are complete, and what it says is checked
against what was done. Lessons stay in the companion seam; `start_lesson` hands
over to it through LibraryPort.
"""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ...cloud import CHILD_UNAVAILABLE, CloudHealth
from ...config import Settings, get_settings
from ...cost import CostController, Routed, TaskKind
from ...ports import AssistantEvent, LibraryPort, Person
from .brains import Brain, Call, Message, Usage
from .lookups import is_command, lookups
from .prompts import ORDERED, UNCHECKED, UNDONE, document_prompt, system_prompt
from .services import Services
from .speech import Sentences, asks_back, claims, is_stop, speakable
from .store import Store
from .tools import (
    TOOLS,
    Context,
    lists_event,
    made_true,
    reminders_event,
    run_tool,
    spoken_time,
    tools_for,
)

log = logging.getLogger("axon.assistant")

__all__ = ["Assistant", "is_stop"]

NO_MODEL = "I can't reach my language model right now."
NOT_DONE = "I haven't done that yet. Could you ask me once more?"
NOT_CHECKED = "I haven't been able to check that. Could you ask me once more?"
DONE = "Done."
LOST = "Sorry, I lost that. Could you say it again?"
MAX_TEXT = 4000
REPLAY_CHARS = 600  # of each earlier tool result
OUTSIDE = "(Text from outside, not kept. Look again if it is needed.)"


def _say(text: str) -> AssistantEvent:
    return AssistantEvent(type="say", data={"text": text})


def _replay(history: list[dict]) -> list[Message]:
    """Earlier turns, with their tool calls as real tool calls. Replaying only the
    words ("I've added milk") taught the local model to say things instead of
    doing them: 5 of 16 requests handled in the first eval."""
    out: list[Message] = []
    for row in history:
        calls = [
            (Call(f"h{row['id']}_{i}", c["name"], c["args"]), c)
            for i, c in enumerate(row["calls"])
        ]
        if calls:
            out.append(Message("assistant", calls=tuple(call for call, _ in calls)))
            out += [
                Message("tool", c["result"], call=call, failed=not c["ok"])
                for call, c in calls
            ]
        if row["text"]:
            out.append(Message(row["role"], row["text"]))
    return out


class Assistant:
    """Implements AssistantPort."""

    def __init__(
        self,
        *,
        sessionmaker: async_sessionmaker[AsyncSession],
        library: LibraryPort,
        local: Brain,
        claude: Brain | None,
        health: CloudHealth,
        controller: CostController,
        services: Services | None = None,
        settings: Settings | None = None,
    ) -> None:
        self._s = settings or get_settings()
        self.store = Store(sessionmaker)
        self._library = library
        self._local = local
        self._claude = claude
        self._health = health
        self._costs = controller
        self._services = services or Services(self._s)
        self._jobs: set[asyncio.Task] = set()
        self._finished: dict[UUID, list[AssistantEvent]] = defaultdict(list)

    # -- which model ----------------------------------------------------------
    async def _brains(
        self, person: Person, task: TaskKind
    ) -> list[tuple[Brain, Routed]]:
        """Models to try, in order. A child only ever gets Claude (app/cloud.py)."""
        child = person.kind == "child"
        routed = await self._costs.route(
            "assistant_child" if child else task, user_id=person.user_id
        )
        order: list[tuple[Brain, Routed]] = []
        if (
            routed.tier == "cloud"
            and self._claude is not None
            and await self._health.available()
        ):
            order.append((self._claude, routed))
        if not child:
            order.append((self._local, Routed(tier="local")))
        return order

    async def brain_for(self, person: Person) -> str:
        """ "claude", "local" or "none", for the screen."""
        order = await self._brains(person, "assistant")
        return order[0][0].name if order else "none"

    # -- one spoken request ---------------------------------------------------
    async def run_turn(
        self, person: Person, text: str
    ) -> AsyncIterator[AssistantEvent]:
        text = text.strip()[:MAX_TEXT]
        if not text or is_stop(text):
            yield AssistantEvent(type="done")
            return
        history = await self.store.recent_turns(
            person.user_id,
            self._s.assistant_history_turns,
            self._s.assistant_history_hours,
        )
        await self.store.add_turn(person.user_id, "user", text)
        spoken: list[str] = []
        used: list[dict] = []
        try:
            async for ev in self._answer(person, text, history, used):
                if ev.type == "say":
                    spoken.append(ev.data["text"])
                yield ev
        finally:  # also when the listener interrupts
            if spoken or used:
                await self.store.add_turn(
                    person.user_id, "assistant", " ".join(spoken), used
                )
        yield AssistantEvent(type="done")

    async def _answer(
        self, person: Person, text: str, history: list[dict], used: list[dict]
    ) -> AsyncIterator[AssistantEvent]:
        """Yields the answer; fills `used` with the tools it took."""
        order = await self._brains(person, "assistant")
        if not order:
            yield _say(CHILD_UNAVAILABLE)
            return
        now = datetime.now(ZoneInfo(person.timezone))
        memories = [m["fact"] for m in await self.store.memories(person.user_id)]
        system = system_prompt(person, now, memories)
        messages = [*_replay(history), Message("user", text)]
        ctx = Context(
            person=person,
            store=self.store,
            services=self._services,
            library=self._library,
            write_document=lambda title, brief, doc_id: self._start_document(
                person, messages, title, brief, doc_id
            ),
            now=now,
        )
        specs = [t.spec() for t in tools_for(person)]
        backed: set[str | None] = {None}  # claims the tools so far make true
        corrected = answered = False
        command = is_command(text)
        said: set[str] = set()

        def speakable_now(s: str) -> bool:
            # "Set a timer" once got "it's still running": wait for a tool.
            return claims(s) in backed and (bool(used) or not command)

        allowed = {t.name for t in tools_for(person)}
        if "app_status" not in allowed:
            backed.add("status")  # a child has no apps to be wrong about
        first = [
            Call(f"look_{i}", name, args)
            for i, (name, args) in enumerate(lookups(text))
            if name in allowed
        ]
        if first:
            messages.append(Message("assistant", calls=tuple(first)))
            async for ev in self._run_all(ctx, first, used, messages, backed):
                yield ev

        for round_no in range(self._s.assistant_max_rounds + 1):
            final = round_no == self._s.assistant_max_rounds
            sentences = Sentences()
            held: list[str] = []  # "I've added…" waits until it is known to be true
            calls: list[Call] = []
            usage = Usage()
            raw_text = ""
            try:
                brain, routed = order[0]
                async for part in brain.step(
                    system, messages, specs, routed.model, final
                ):
                    if isinstance(part, Usage):
                        usage = part
                    elif isinstance(part, Call):
                        calls.append(part)
                    else:
                        raw_text += part
                        for s in sentences.feed(part):
                            if held or not speakable_now(s):
                                held.append(s)
                            elif s not in said:  # a second try may repeat itself
                                said.add(s)
                                answered = True
                                yield _say(s)
            except (asyncio.CancelledError, GeneratorExit):
                # Interrupted: Claude still bills what it wrote, so count it.
                sent = sum(len(m.text) for m in messages) + len(system)
                await self._meter(
                    "assistant",
                    person,
                    routed,
                    Usage(sent // 4, len(raw_text) // 4 + 1),
                )
                raise
            except Exception as exc:  # noqa: BLE001 - try the next model, never crash
                log.warning("%s failed (%s)", order[0][0].name, type(exc).__name__)
                if order[0][1].tier == "cloud":
                    self._health.failed(exc)
                order = order[1:]
                if raw_text or not order:
                    yield _say(
                        CHILD_UNAVAILABLE if person.kind == "child" else NO_MODEL
                    )
                    return
                continue
            await self._meter("assistant", person, routed, usage)
            for s in sentences.flush():
                if held or not speakable_now(s):
                    held.append(s)
                elif s not in said:
                    said.add(s)
                    answered = True
                    yield _say(s)

            messages.append(
                Message("assistant", raw_text, calls=tuple(calls), raw=usage.raw)
            )
            if calls and not final:
                async for ev in self._run_all(ctx, calls, used, messages, backed):
                    yield ev
                continue
            if first and answered:
                # The question is answered; an offer tacked on can just be dropped.
                held = [
                    s for s in held if claims(s) not in {"promise", "proposal"} - backed
                ]
            unbacked = {claims(s) for s in held} - backed
            asked = any(asks_back(s) for s in held)
            if unbacked or (command and not used and not asked):
                only_looked = unbacked == {"status"}
                if corrected or final:
                    yield _say(NOT_CHECKED if only_looked else NOT_DONE)
                    return
                corrected = True
                nudge = ORDERED if command and not used else UNDONE
                messages.append(Message("user", UNCHECKED if only_looked else nudge))
                continue
            for s in held:
                if s not in said:
                    yield _say(s)
            if not (held or answered):  # silence would sound like a crash
                yield _say(DONE if "action" in backed else LOST)
            return

    async def _run_all(
        self,
        ctx: Context,
        calls: list[Call],
        used: list[dict],
        messages: list[Message],
        backed: set[str | None],
    ) -> AsyncIterator[AssistantEvent]:
        """Run tools in order, adding to the turn's `messages` and what is `backed`."""
        for call in calls:
            tool = TOOLS.get(call.name)
            if tool:
                yield AssistantEvent(type="tool", data={"label": tool.label})
            result, ok = await self._run(ctx, call, used)
            if ok and tool:
                backed |= made_true(tool)
            messages.append(Message("tool", result, call=call, failed=not ok))
            for ev in ctx.events:
                yield ev
            ctx.events.clear()

    async def _run(
        self, ctx: Context, call: Call, used: list[dict]
    ) -> tuple[str, bool]:
        """Run a tool to the end and note it, even if the listener interrupts:
        half-remembering "remind me" would set the reminder twice."""

        async def work() -> tuple[str, bool]:
            try:
                result, ok = await run_tool(ctx, call.name, call.args)
            except Exception:
                log.exception("tool %s failed", call.name)
                result, ok = "That didn't work because of an internal error.", False
            tool = TOOLS.get(call.name)
            kept = OUTSIDE if tool and tool.untrusted else result[:REPLAY_CHARS]
            used.append(
                {"name": call.name, "args": call.args, "result": kept, "ok": ok}
            )
            return result, ok

        task = asyncio.create_task(work())
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            await task
            raise

    async def _meter(
        self, task: TaskKind, person: Person, routed: Routed, usage: Usage
    ) -> None:
        if routed.tier != "cloud":
            return
        await self._costs.record(
            task=task,
            role="assistant",
            routed=routed,
            input_tokens=usage.input_tokens,
            cached_input_tokens=0,
            output_tokens=usage.output_tokens,
            checkout_id=None,
            user_id=person.user_id,
        )

    # -- documents, written in the background ---------------------------------
    def _start_document(
        self,
        person: Person,
        messages: list[Message],
        title: str,
        brief: str,
        document_id: int | None,
    ) -> None:
        talk = [m for m in messages if m.role in ("user", "assistant") and m.text][-12:]
        task = asyncio.create_task(
            self._write_document(person, talk, title, brief, document_id)
        )
        self._jobs.add(task)
        task.add_done_callback(self._jobs.discard)

    async def _write_document(
        self,
        person: Person,
        talk: list[Message],
        title: str,
        brief: str,
        document_id: int | None,
    ) -> None:
        def push(event: AssistantEvent) -> None:
            # Looked up each time: `pending` takes the whole list away.
            self._finished[person.user_id].append(event)

        try:
            old = (
                await self.store.document(person.user_id, document_id)
                if document_id
                else None
            )
            said = "\n".join(
                f"{person.name if m.role == 'user' else 'Jarvis'}: {m.text}"
                for m in talk
            )
            ask = f"Title: {title}\n\nBrief:\n{brief}\n\nConversation:\n{said}"
            if old:
                ask += f"\n\nCurrent version to revise:\n{old['body']}"
            now = datetime.now(ZoneInfo(person.timezone))
            body = await self._compose(person, document_prompt(person, now), ask)
            doc_id = await self.store.save_document(
                person.user_id, title, body, document_id
            )
            push(
                AssistantEvent(
                    type="document", data={"id": doc_id, "title": title, "body": body}
                )
            )
            push(await self._documents_event(person))
            push(_say(f"{speakable(title)} is ready, on your screen."))
        except Exception as exc:  # noqa: BLE001 - tell the person instead
            log.warning("document failed (%s)", type(exc).__name__)
            push(_say(f"I couldn't finish writing {speakable(title)}."))

    async def _compose(self, person: Person, system: str, ask: str) -> str:
        for brain, routed in await self._brains(person, "document"):
            model = self._s.model_document if routed.tier == "cloud" else None
            body, usage = "", Usage()
            try:
                async for part in brain.step(system, [Message("user", ask)], [], model):
                    if isinstance(part, str):
                        body += part
                    elif isinstance(part, Usage):
                        usage = part
            except Exception as exc:  # noqa: BLE001
                log.warning("%s failed writing (%s)", brain.name, type(exc).__name__)
                if routed.tier == "cloud":
                    self._health.failed(exc)
                continue
            await self._meter(
                "document", person, routed.model_copy(update={"model": model}), usage
            )
            if body.strip():
                return body.strip()
        raise RuntimeError("no model wrote anything")

    # -- state for the screen -------------------------------------------------
    async def _documents_event(self, person: Person) -> AssistantEvent:
        docs = await self.store.documents(person.user_id)
        return AssistantEvent(type="documents", data={"items": docs})

    async def snapshot(self, person: Person) -> list[AssistantEvent]:
        return [
            await lists_event(self.store),
            await reminders_event(self.store, person),
            await self._documents_event(person),
        ]

    async def pending(self, person: Person) -> list[AssistantEvent]:
        """Reminders now due and documents just finished. A reminder comes back
        until a device confirms it with `tap(person, "announced", id)`."""
        now = datetime.now(UTC)
        rows = await self.store.take_due(person.user_id, now)
        events = [
            AssistantEvent(
                type="reminder",
                data={
                    "id": r["id"],
                    "kind": r["kind"],
                    "text": self._announce(r, person),
                },
            )
            for r in rows
        ]
        return events + self._finished.pop(person.user_id, [])

    @staticmethod
    def _announce(row: dict, person: Person) -> str:
        now = datetime.now(ZoneInfo(person.timezone))
        late = (now - row["due_at"]).total_seconds() > 120
        when = f", from {spoken_time(row['due_at'], now)}" if late else ""
        if row["kind"] == "timer":
            name = "" if row["text"] == "timer" else f"{row['text']} "
            return f"{person.name}, your {name}timer is done{when}."
        return f"{person.name}, a reminder{when}: {row['text']}"

    # -- taps on the screen ---------------------------------------------------
    async def tap(
        self, person: Person, action: str, item_id: int
    ) -> list[AssistantEvent]:
        """Direct edits from the page, no model involved."""
        if action == "toggle_item":
            await self.store.toggle(item_id)
            return [await lists_event(self.store)]
        if action == "clear_done":
            await self.store.clear_done()
            return [await lists_event(self.store)]
        if action == "cancel_reminder":
            await self.store.cancel_reminder(person.user_id, item_id)
            return [await reminders_event(self.store, person)]
        if action == "announced":
            await self.store.settle(person.user_id, item_id, datetime.now(UTC))
            return [await reminders_event(self.store, person)]
        if action == "open_document":
            doc = await self.store.document(person.user_id, item_id)
            return [AssistantEvent(type="document", data=doc)] if doc else []
        return []

    async def aclose(self) -> None:
        jobs = list(self._jobs)
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        for part in (self._services, self._local, self._claude):
            if part is not None:
                await part.aclose()
