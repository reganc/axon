"""Household profiles: who may create them, PIN checks, and closing dev tokens."""

from __future__ import annotations

import pytest

from app.config import get_settings
from app.deps import auth
from app.seams.identity.profiles import hash_pin, pin_matches

from .conftest import exec_sql, requires_db

pytestmark = requires_db


@pytest.fixture
async def household(client):
    await exec_sql("DELETE FROM profiles")
    yield client
    await exec_sql("DELETE FROM profiles")


def _create(client, name="Pat", kind="adult", pin="246810", token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    body = {"name": name, "kind": kind, "pin": pin}
    return client.post("/auth/profiles", json=body, headers=headers)


def test_pin_hash_is_salted():
    a, b = hash_pin("1234"), hash_pin("1234")
    assert a != b and "1234" not in a
    assert pin_matches("1234", a) and not pin_matches("1235", a)


def test_setup_then_only_an_adult_adds_people(household):
    assert _create(household, kind="child", pin="1234").status_code == 409
    first = _create(household)
    assert first.status_code == 201, first.text
    adult = first.json()["token"]
    assert _create(household, name="Eve").status_code == 403

    kid = _create(household, name="Sam", kind="child", pin="1234", token=adult)
    assert kid.status_code == 201
    assert _create(household, name="Eve", token=kid.json()["token"]).status_code == 403
    # a development token never counts as an adult, whatever its role
    dev = auth().issue_token(first.json()["profile"]["id"], "admin")
    assert _create(household, name="Eve", token=dev).status_code == 403
    assert _create(household, name="sam", token=adult).status_code == 409


@pytest.mark.parametrize("pin", ["123", "abcd", "12345"])
def test_weak_adult_pins_are_refused(household, pin):
    assert _create(household, pin=pin).status_code in (409, 422)


def test_login_and_lockout(household, monkeypatch):
    pid = _create(household).json()["profile"]["id"]
    login = lambda pin: household.post(  # noqa: E731
        "/auth/login", json={"profile_id": pid, "pin": pin}
    )
    ok = login("246810")
    assert ok.status_code == 200
    who = auth().verify(ok.json()["token"])
    assert (str(who.user_id), who.role, who.profile) == (pid, "author", "adult")

    limit = get_settings().pin_max_attempts
    assert [login("000000").status_code for _ in range(limit)] == [401] * limit
    assert login("246810").status_code == 429  # right PIN, but locked


def test_success_resets_the_count(household):
    pid = _create(household).json()["profile"]["id"]
    for _ in range(3):
        for _ in range(get_settings().pin_max_attempts - 1):
            household.post("/auth/login", json={"profile_id": pid, "pin": "0000"})
        r = household.post("/auth/login", json={"profile_id": pid, "pin": "246810"})
        assert r.status_code == 200


def test_dev_tokens_close_once_a_profile_exists(household, monkeypatch):
    monkeypatch.setattr(get_settings(), "open_tokens", False)
    body = {"user_id": "11111111-1111-1111-1111-111111111111", "role": "admin"}
    assert household.get("/auth/profiles").json()["open_tokens"] is True
    assert household.post("/auth/token", json=body).status_code == 200
    _create(household)
    assert household.post("/auth/token", json=body).status_code == 403
    listed = household.get("/auth/profiles").json()
    assert listed["open_tokens"] is False
    assert set(listed["profiles"][0]) == {"id", "name", "kind"}  # nothing about PINs
