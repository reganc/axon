"""WebSocket: the household assistant. One socket carries a whole conversation.

`WS /ws/assistant`. The first message must authenticate; the token travels in it,
not in the URL, so it stays out of access logs:

  client -> server (JSON) : {type: auth, token, timezone, dictate?}
                            {type: say, text}              a typed request
                            {type: listen, follow_up?}     open the mic window now
                            {type: stop}                   stop answering / listening
                            {type: wake, enabled}          wake word on or off
                            {type: tap, action, id}        a tap on a list, reminder…
  client -> server (bytes): 16 kHz mono PCM16, continuously while the mic is on

  server -> client : {type: hello, data: {name, kind, brain}}
                     {type: wake|listening|speech_start|nothing_heard|thinking|stopped}
                     {type: heard, data: {text}}
                     and every AssistantEvent (say, tool, lists, reminder, done, …)

Only a profile token (issued after a PIN check) reaches the assistant. With
`dictate`, the socket only listens: it sends `heard` and leaves the words to the
page (a lesson uses this), so any valid token will do.

Audio is transcribed in memory and never stored or logged.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from zoneinfo import ZoneInfo

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool

from ...cloud import child_session
from ...config import get_settings
from ...deps import assistant, auth, ear_models, profiles, stt_engine
from ...errors import AuthError, DomainError
from ...ports import AssistantEvent, Person
from ...seams.assistant.speech import is_stop, strip_wake
from ...voice.ear import Ear

log = logging.getLogger("axon.ws.assistant")
router = APIRouter()

_POLICY_VIOLATION = 1008
_AUTH_TIMEOUT_S = 10
_PENDING_POLL_S = 1.0
_MAX_FRAME = 64_000  # 2 s of audio; a browser sends 80 ms at a time
_MAX_QUEUED_FRAMES = 250


@router.websocket("/ws/assistant")
async def assistant_ws(ws: WebSocket) -> None:
    await ws.accept()
    try:
        person, dictate = await _authenticate(ws)
    except (WebSocketDisconnect, RuntimeError):
        return
    except (DomainError, TimeoutError, ValueError, KeyError) as exc:
        reason = str(exc) if isinstance(exc, DomainError) else "sign in first"
        with contextlib.suppress(RuntimeError, WebSocketDisconnect):
            await ws.send_json({"type": "error", "data": {"reason": reason}})
            await ws.close(code=_POLICY_VIOLATION, reason=reason)
        return
    # Inherited by every task below.
    child_session.set(person is not None and person.kind == "child")
    await _Session(ws, person, dictate).run()


async def _authenticate(ws: WebSocket) -> tuple[Person | None, bool]:
    raw = await asyncio.wait_for(ws.receive_text(), _AUTH_TIMEOUT_S)
    msg = json.loads(raw)
    if not isinstance(msg, dict) or msg.get("type") != "auth":
        raise AuthError("sign in first")
    principal = auth().verify(str(msg.get("token") or ""))
    dictate = bool(msg.get("dictate"))
    profile = principal.profile and await profiles().get(principal.user_id)
    if not profile:
        if dictate and not principal.profile:
            return None, True
        raise AuthError("sign in with your profile and PIN")
    person = Person(
        user_id=profile.id,
        name=profile.name,
        kind=profile.kind,  # from the database, so a change applies at once
        timezone=_timezone(msg.get("timezone")),
    )
    return person, dictate


def _timezone(name: object) -> str:
    try:
        return ZoneInfo(str(name)).key if name else get_settings().home_timezone
    except (ValueError, OSError, KeyError):  # ZoneInfoNotFoundError is a KeyError
        return get_settings().home_timezone


class _Session:
    def __init__(self, ws: WebSocket, person: Person | None, dictate: bool) -> None:
        self._ws = ws
        self._person = person  # None only when dictating without a profile
        self._dictate = dictate
        self._assistant = assistant()
        self._turn: asyncio.Task | None = None
        self._send_lock = asyncio.Lock()
        self._frames: asyncio.Queue[bytes] = asyncio.Queue(_MAX_QUEUED_FRAMES)
        self._ear: Ear | None = None
        # `Ear` is not thread-safe, and `feed` runs in a thread.
        self._ear_lock = asyncio.Lock()
        self._wake_enabled = True
        self._follow_up = False  # the open window is a follow-up, not a request

    async def run(self) -> None:
        helpers = [asyncio.create_task(self._hear())]
        try:
            await self._greet()
            if self._person:
                helpers.append(asyncio.create_task(self._watch_pending()))
            await self._receive()
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            for task in (*helpers, self._turn):
                if task:
                    task.cancel()
            await asyncio.gather(
                *helpers, *([self._turn] if self._turn else []), return_exceptions=True
            )

    async def _greet(self) -> None:
        if self._dictate or not self._person:
            await self._send("hello")
            return
        await self._send(
            "hello",
            name=self._person.name,
            kind=self._person.kind,
            brain=await self._assistant.brain_for(self._person),
        )
        for ev in await self._assistant.snapshot(self._person):
            await self._emit(ev)

    # -- out ------------------------------------------------------------------
    async def _send(self, type_: str, **data) -> None:
        async with self._send_lock:
            await self._ws.send_json({"type": type_, "data": data})

    async def _emit(self, ev: AssistantEvent) -> None:
        await self._send(ev.type, **ev.data)

    # -- in -------------------------------------------------------------------
    async def _receive(self) -> None:
        while True:
            packet = await self._ws.receive()
            if packet["type"] == "websocket.disconnect":
                return
            if packet.get("bytes") is not None:
                frame = packet["bytes"]
                if len(frame) <= _MAX_FRAME and not self._frames.full():
                    self._frames.put_nowait(frame)
                continue
            try:
                msg = json.loads(packet.get("text") or "")
            except ValueError:
                continue
            if isinstance(msg, dict):
                await self._command(msg)

    async def _command(self, msg: dict) -> None:
        kind = msg.get("type")
        if kind == "listen":
            follow_up = bool(msg.get("follow_up"))
            if not follow_up:
                await self._stop_turn()
            await self._open_window(follow_up)
        elif kind == "stop":
            await self._stop_turn()
            async with self._ear_lock:
                if self._ear:
                    self._ear.cancel()
            await self._send("stopped")
        elif kind == "wake":
            self._wake_enabled = bool(msg.get("enabled"))
            async with self._ear_lock:
                if self._ear:
                    self._ear.wake_enabled = self._wake_enabled
        elif not self._person:
            return
        elif kind == "say" and not self._dictate:
            await self._start_turn(str(msg.get("text") or ""))
        elif kind == "tap":
            item = msg.get("id")
            item_id = item if isinstance(item, int) else 0
            events = await self._assistant.tap(
                self._person, str(msg.get("action")), item_id
            )
            for ev in events:
                await self._emit(ev)

    # -- answering ------------------------------------------------------------
    async def _stop_turn(self) -> None:
        turn, self._turn = self._turn, None
        if turn and not turn.done():
            turn.cancel()
            await asyncio.gather(turn, return_exceptions=True)

    async def _start_turn(self, text: str) -> None:
        while self._turn:  # typing and speech can both get here at once
            await self._stop_turn()
        self._turn = asyncio.create_task(self._run_turn(text))

    async def _run_turn(self, text: str) -> None:
        await self._send("thinking")
        turn = self._assistant.run_turn(self._person, text)
        try:
            async with contextlib.aclosing(turn):
                async for ev in turn:
                    await self._emit(ev)
        except (WebSocketDisconnect, RuntimeError):
            pass  # the page went away mid-answer
        except Exception:
            log.exception("assistant turn failed")
            await self._send("say", text="Sorry, something went wrong on my side.")
            await self._send("done")

    async def _watch_pending(self) -> None:
        while True:
            try:
                for ev in await self._assistant.pending(self._person):
                    await self._emit(ev)
            except (WebSocketDisconnect, RuntimeError):
                return
            except Exception:
                log.warning("checking reminders failed", exc_info=True)
                await asyncio.sleep(10)
            await asyncio.sleep(_PENDING_POLL_S)

    # -- hearing --------------------------------------------------------------
    async def _open_ear(self) -> Ear:
        if self._ear is None:
            models = ear_models()
            await run_in_threadpool(models.load)
            self._ear = Ear(models)
            self._ear.wake_enabled = self._wake_enabled
        return self._ear

    async def _open_window(self, follow_up: bool) -> None:
        async with self._ear_lock:
            (await self._open_ear()).listen()
        self._follow_up = follow_up
        await self._send("listening", follow_up=follow_up)

    async def _hear(self) -> None:
        while True:
            frame = await self._frames.get()
            try:
                async with self._ear_lock:
                    ear = await self._open_ear()
                    events = await run_in_threadpool(ear.feed, frame)
                for ev in events:
                    if ev.kind == "wake":
                        self._follow_up = False
                        await self._stop_turn()  # "Hey Jarvis" interrupts him
                        await self._send("wake")
                    elif ev.kind == "clip":
                        await self._heard(ev.audio)
                    else:
                        await self._send(ev.kind)
            except (WebSocketDisconnect, RuntimeError):
                return
            except Exception:
                log.exception("hearing failed")
                await self._send("nothing_heard")

    async def _heard(self, audio) -> None:
        text = strip_wake(await run_in_threadpool(stt_engine().transcribe, audio))
        if not text:
            # Only "Jarvis" was caught: the request is still coming.
            if not self._follow_up:
                self._follow_up = True  # once
                await self._open_window(True)
            else:
                await self._send("nothing_heard")
            return
        if is_stop(text):
            await self._stop_turn()
            await self._send("stopped")
            return
        await self._send("heard", text=text)
        if not self._dictate:
            await self._start_turn(text)
