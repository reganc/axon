"""Reminders that reach a phone: when, once, and only the right person's."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from app import deps
from app.config import Settings
from app.seams.assistant.services import Services
from app.seams.assistant.store import Store, phone_text
from app.seams.identity.profiles import Profiles
from app.workers import phone

from .conftest import exec_sql, requires_db

TZ = "America/Chicago"


def _row(kind="reminder", text="call the dentist", due=None):
    due = due or datetime(2026, 3, 2, 21, 0, tzinfo=UTC)  # 3 PM in Chicago
    return SimpleNamespace(kind=kind, text=text, due_at=due, timezone=TZ)


def test_what_the_phone_shows():
    due = _row().due_at
    assert phone_text(_row(), due) == "Reminder: call the dentist"
    late = phone_text(_row(), due + timedelta(hours=1))
    assert late == "Reminder: call the dentist (from 3:00 PM)"
    assert "from Monday 3:00 PM" in phone_text(_row(), due + timedelta(days=1))
    assert phone_text(_row("timer", "pasta"), due) == "Your pasta timer is done."
    assert phone_text(_row("timer", "timer"), due) == "Your timer is done."


class _Bot:
    """Stands in for llm-app."""

    def __init__(self):
        self.up, self.texts = True, []

    def services(self, settings) -> Services:
        def handle(request: httpx.Request) -> httpx.Response:
            assert request.url.path == "/v1/notify/telegram/send"
            if not self.up:
                return httpx.Response(502)
            self.texts.append(json.loads(request.content)["text"])
            return httpx.Response(200, json={"sent": True})

        return Services(
            settings, httpx.AsyncClient(transport=httpx.MockTransport(handle))
        )


@pytest.fixture
async def world(seams):
    await exec_sql("DELETE FROM profiles")
    bot, settings = _Bot(), Settings(_env_file=None)
    store, services = Store(seams.sm), bot.services(settings)

    async def person(alerts=True):
        uid = uuid4()
        await exec_sql("INSERT INTO users (id) VALUES (:i)", i=uid)
        await exec_sql(
            "INSERT INTO profiles (id, name, kind, pin_hash, phone_alerts)"
            " VALUES (:i, :n, 'adult', 'x', :a)",
            i=uid, n=str(uid), a=alerts,
        )  # fmt: skip
        return uid

    async def add(uid, ago_s, kind="reminder", repeat="none"):
        due = datetime.now(UTC) - timedelta(seconds=ago_s)
        return await store.add_reminder(
            uid, text="call", kind=kind, due=due, repeat=repeat, tz=TZ
        )

    yield SimpleNamespace(
        bot=bot, store=store, person=person, add=add,
        run=lambda: phone.run_once(store, services, settings),
    )  # fmt: skip
    await exec_sql("DELETE FROM profiles")


@requires_db
async def test_nobody_listening_sends_it_to_the_phone_once(world):
    me, other = await world.person(), await world.person(alerts=False)
    await world.add(me, 30)
    await world.add(me, 30, kind="timer")
    await world.add(me, 2)  # an open Jarvis still has time to say it
    await world.add(other, 30)
    assert await world.run() == 2
    assert world.bot.texts == ["Reminder: call", "Your call timer is done."]
    assert await world.run() == 0
    assert len(await world.store.active_reminders(me)) == 1
    assert len(await world.store.active_reminders(other)) == 1  # waits for a device


@requires_db
async def test_said_out_loud_reminders_also_go_but_timers_do_not(world):
    me, now = await world.person(), datetime.now(UTC)
    for kind in ("reminder", "timer"):
        rid = await world.add(me, 1, kind=kind)
        await world.store.take_due(me, now)
        await world.store.settle(me, rid, now)
        await world.store.settle(me, rid, now)  # a second device confirms too
    assert await world.run() == 1
    assert world.bot.texts == ["Reminder: call"]


@requires_db
async def test_a_repeating_reminder_moves_on_without_any_device(world):
    me = await world.person()
    await world.add(me, 60, repeat="daily")
    await world.run()
    (row,) = await world.store.active_reminders(me)
    assert row["due_at"] > datetime.now(UTC) + timedelta(hours=20)


@requires_db
async def test_an_outage_delays_a_message_but_does_not_lose_it(world):
    me = await world.person()
    await world.add(me, 60)
    world.bot.up = False
    assert await world.run() == 0
    world.bot.up = True
    assert await world.run() == 0  # not hammered: waits before the next try
    await exec_sql("UPDATE phone_messages SET try_after = now() - interval '1 s'")
    assert await world.run() == 1
    # one nobody could deliver for a day is dropped, not sent stale
    await world.add(me, 60)
    world.bot.up = False
    await world.run()
    world.bot.up = True
    await exec_sql(
        "UPDATE phone_messages SET created_at = now() - interval '25 h',"
        " try_after = now() - interval '1 s'"
    )
    assert await world.run() == 0
    assert len(world.bot.texts) == 1


@requires_db
async def test_turning_the_phone_on_does_not_send_old_reminders(world):
    me, days = await world.person(), 3 * 24 * 3600
    await world.add(me, days)
    await world.add(me, days, repeat="daily")
    assert await world.run() == 0
    old, daily = await world.store.active_reminders(me)
    assert old["due_at"] < datetime.now(UTC) < daily["due_at"]


@requires_db
async def test_turning_it_off_drops_what_was_waiting(world, seams):
    me = await world.person()
    await world.add(me, 60)
    world.bot.up = False
    await world.run()
    await Profiles(seams.sm).set_phone_alerts(me, False)
    world.bot.up = True
    await exec_sql("UPDATE phone_messages SET try_after = now() - interval '1 s'")
    assert await world.run() == 0


def _profile(client, name, kind="adult", token=None):
    r = client.post(
        "/auth/profiles",
        json={"name": name, "kind": kind, "pin": "246810"},
        headers={"Authorization": f"Bearer {token}"} if token else {},
    )
    return r.json()["token"]


@requires_db
async def test_turning_it_on_proves_it_works(client, monkeypatch):
    await exec_sql("DELETE FROM profiles")
    bot = _Bot()
    services = bot.services(Settings(_env_file=None))
    monkeypatch.setattr("app.api.routers.auth.assistant_services", lambda: services)
    pat = _profile(client, "Pat")
    ann, kid = _profile(client, "Ann", token=pat), _profile(client, "Sam", "child", pat)

    def alerts(token, on=None):
        h = {"Authorization": f"Bearer {token}"}
        if on is None:
            return client.get("/auth/alerts", headers=h)
        return client.put("/auth/alerts", json={"on": on}, headers=h)

    assert alerts(kid).status_code == 403 and alerts(kid, True).status_code == 403
    assert client.get("/auth/alerts").status_code == 401
    bot.up = False
    assert alerts(pat, True).status_code == 409
    assert alerts(pat).json() == {"on": False}
    bot.up = True
    assert alerts(pat, True).status_code == 200 and len(bot.texts) == 1
    assert alerts(pat).json() == {"on": True}
    assert alerts(ann, True).status_code == 409  # one phone, one person
    assert len(bot.texts) == 1  # and it hears nothing of the attempt
    assert alerts(pat, False).json() == {"on": False}
    assert alerts(ann, True).status_code == 200
    await exec_sql("DELETE FROM profiles")


def test_one_client_for_the_api():
    assert deps.assistant()._services is deps.assistant_services()
