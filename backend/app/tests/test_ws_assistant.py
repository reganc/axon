"""WS /ws/assistant end to end over the app, with a scripted model and ear."""

from __future__ import annotations

import numpy as np
import pytest
from starlette.websockets import WebSocketDisconnect

from app import deps
from app.api.ws import assistant as ws_module
from app.seams.assistant import Assistant
from app.voice.ear import EarEvent

from .conftest import exec_sql, requires_db
from .test_assistant import Script, _Costs, _Health

pytestmark = requires_db


@pytest.fixture
async def signed_in(client):
    await exec_sql("DELETE FROM profiles")
    body = {"name": "Pat", "kind": "adult", "pin": "246810"}
    yield client.post("/auth/profiles", json=body).json()
    await exec_sql("DELETE FROM profiles")


def _wire(monkeypatch, *rounds):
    a = Assistant(
        sessionmaker=deps.db.session_factory(), library=deps.library(),
        local=Script(*rounds), claude=None, health=_Health(False),
        controller=_Costs("local"),
    )  # fmt: skip
    monkeypatch.setattr(ws_module, "assistant", lambda: a)


def _until(ws, kind):
    seen = []
    while not seen or seen[-1]["type"] != kind:
        seen.append(ws.receive_json())
        assert len(seen) < 50
    return seen


@pytest.mark.parametrize(
    "first", [{"type": "say", "text": "hi"}, {"type": "auth", "token": "x"}, []]
)
def test_nothing_happens_before_a_valid_sign_in(client, first):
    with client.websocket_connect("/ws/assistant") as ws:
        ws.send_json(first)
        assert ws.receive_json()["type"] == "error"
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        assert closed.value.code == 1008


def test_a_development_token_is_not_enough(client, signed_in):
    token = deps.auth().issue_token(signed_in["profile"]["id"], "admin")
    with client.websocket_connect("/ws/assistant") as ws:
        ws.send_json({"type": "auth", "token": token})
        assert "PIN" in ws.receive_json()["data"]["reason"]


def test_typed_turn(client, signed_in, monkeypatch):
    _wire(monkeypatch, ["Hello Pat."])
    with client.websocket_connect("/ws/assistant") as ws:
        ws.send_json(
            {"type": "auth", "token": signed_in["token"], "timezone": "nope/nope"}
        )
        hello = ws.receive_json()
        assert hello["data"] == {"name": "Pat", "kind": "adult", "brain": "local"}
        ws.send_json({"type": "say", "text": "hi"})
        seen = _until(ws, "done")
    assert [e["data"]["text"] for e in seen if e["type"] == "say"] == ["Hello Pat."]


def test_spoken_turn(client, signed_in, monkeypatch):
    _wire(monkeypatch, ["It's noon."])
    clip = np.zeros(16000, dtype=np.float32)

    class FakeEar:
        wake_enabled = True

        def __init__(self, _models):
            self.script = [
                [EarEvent("wake")],
                [EarEvent("clip", clip)],
                [EarEvent("clip", clip)],
            ]

        def feed(self, _pcm):
            return self.script.pop(0) if self.script else []

        def listen(self):
            pass

        def cancel(self):
            pass

    class Models:
        def load(self):
            pass

    heard = iter(["Hey Jarvis.", "Jarvis, what time is it?"])

    class Stt:
        def transcribe(self, _audio):
            return next(heard)

    monkeypatch.setattr(ws_module, "Ear", FakeEar)
    monkeypatch.setattr(ws_module, "ear_models", Models)
    monkeypatch.setattr(ws_module, "stt_engine", Stt)
    with client.websocket_connect("/ws/assistant") as ws:
        ws.send_json({"type": "auth", "token": signed_in["token"]})
        for _ in range(3):
            ws.send_bytes(b"\0" * 2560)
        kinds = [
            e
            for e in _until(ws, "done")
            if e["type"] not in ("hello", "lists", "reminders", "documents")
        ]
    # "Hey Jarvis" alone keeps the window open for the request itself
    assert [e["type"] for e in kinds] == [
        "wake",
        "listening",
        "heard",
        "thinking",
        "say",
        "done",
    ]
    assert kinds[2]["data"]["text"] == "what time is it?"


def test_dictation_only_listens(client, signed_in, monkeypatch):
    _wire(monkeypatch)  # a turn would fail: nothing is scripted
    token = deps.auth().issue_token("11111111-1111-1111-1111-111111111111")
    with client.websocket_connect("/ws/assistant") as ws:
        ws.send_json({"type": "auth", "token": token, "dictate": True})
        assert ws.receive_json() == {"type": "hello", "data": {}}
        ws.send_json({"type": "say", "text": "hi"})
        ws.send_json({"type": "tap", "action": "clear_done", "id": 0})
        ws.send_json({"type": "stop"})
        assert ws.receive_json()["type"] == "stopped"  # and nothing before it
