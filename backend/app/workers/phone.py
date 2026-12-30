"""phone — reminders to the user's phone, whether or not a Jarvis is open.

An open Jarvis says a reminder out loud and confirms it; the store then queues it
for the phone too. One that nobody confirms in time goes to the phone alone. The
queue survives restarts and outages, so a message can at worst arrive twice.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime

from .. import db
from ..config import Settings, get_settings
from ..seams.assistant.services import ServiceError, Services
from ..seams.assistant.store import Store

log = logging.getLogger("axon.phone")


async def run_once(store: Store, services: Services, settings: Settings) -> int:
    """Queue what is overdue and send what is waiting. Returns how many went out."""
    now = datetime.now(UTC)
    await store.hand_to_phone(now, settings.phone_grace_s, settings.phone_give_up_h)
    sent = 0
    for message in await store.take_phone_messages(
        datetime.now(UTC), settings.phone_give_up_h
    ):
        try:
            await services.phone(message["text"])
        except ServiceError as exc:
            log.warning("a phone message is waiting: %s", exc)
            continue
        await store.phone_message_sent(message["id"])
        sent += 1
    return sent


async def run_forever() -> None:
    s = get_settings()
    store, services = Store(db.session_factory()), Services(s)
    log.info("phone worker up")
    try:
        while True:
            try:
                await run_once(store, services, s)
            except Exception:  # noqa: BLE001 - keep going despite a bad pass
                log.exception("phone pass failed; continuing")
                await asyncio.sleep(10)
            await asyncio.sleep(s.phone_poll_s)
    finally:
        await services.aclose()
