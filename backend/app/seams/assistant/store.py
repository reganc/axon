"""store.py — the household's data: lists, reminders, memories, turns, documents."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import Text, delete, func, literal, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ...tables import (
    assistant_documents,
    assistant_memories,
    assistant_turns,
    household_items,
    phone_messages,
    profiles,
    reminders,
)

CLAIM_S = 20
MAX_MEMORIES = 60


def list_key(name: str) -> str:
    """ "My Shopping List" and "groceries" are the same list as "shopping"."""
    key = re.sub(r"\b(?:the|my|our|list)\b", " ", name.lower())
    key = re.sub(r"[^a-z0-9]+", " ", key).strip()
    if key in {"grocery", "groceries", "shop", "store"}:
        return "shopping"
    if key in {"to do", "todo", "todos", "to dos", "task", "tasks", ""}:
        return "to-do"
    return key


def next_occurrence(due: datetime, repeat: str, tz: str, now: datetime) -> datetime:
    """The next time a repeating reminder is due: same wall-clock time, so it
    doesn't drift across a daylight-saving change."""
    local = due.astimezone(ZoneInfo(tz))
    step = 7 if repeat == "weekly" else 1
    while True:
        local = local + timedelta(days=step)  # wall-clock arithmetic
        if repeat == "weekdays" and local.weekday() >= 5:
            continue
        if local.astimezone(UTC) > now:
            return local.astimezone(UTC)


def phone_text(row, now: datetime) -> str:
    """What the phone shows for a due reminder or timer."""
    due = row.due_at.astimezone(ZoneInfo(row.timezone))
    late = ""
    if now - row.due_at > timedelta(minutes=2):
        day = "" if now.astimezone(due.tzinfo).date() == due.date() else f"{due:%A} "
        late = f" (from {day}{f'{due:%I:%M %p}'.lstrip('0')})"
    if row.kind == "reminder":
        return f"Reminder: {row.text}{late}"
    name = "Your timer" if row.text == "timer" else f"Your {row.text} timer"
    return f"{name} is done{late}."


class Store:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self._sm = sessionmaker

    async def _all(self, stmt) -> list[dict]:
        async with self._sm() as session:
            return [dict(r._mapping) for r in await session.execute(stmt)]

    async def _write(self, stmt) -> list[dict]:
        async with self._sm() as session, session.begin():
            result = await session.execute(stmt)
            return [dict(r._mapping) for r in result] if result.returns_rows else []

    # -- lists (shared) -------------------------------------------------------
    async def items(self) -> list[dict]:
        c = household_items.c
        return await self._all(
            select(c.id, c.list_name, c.text, c.done).order_by(c.list_name, c.id)
        )

    async def add_items(self, user_id: UUID, list_name: str, texts: list[str]) -> list:
        """Adds what isn't already open on the list; returns what was added."""
        key = list_key(list_name)
        open_now = {
            i["text"].lower()
            for i in await self.items()
            if i["list_name"] == key and not i["done"]
        }
        fresh = [
            t
            for t in dict.fromkeys(x.strip() for x in texts)
            if t.lower() not in open_now
        ]
        if fresh:
            await self._write(
                household_items.insert().values(
                    [{"list_name": key, "text": t, "added_by": user_id} for t in fresh]
                )
            )
        return fresh

    async def match_items(self, list_name: str, texts: list[str]) -> list[dict]:
        """Open items on the list that the spoken words refer to."""
        key = list_key(list_name)
        mine = [
            i for i in await self.items() if i["list_name"] == key and not i["done"]
        ]
        found: dict[int, dict] = {}
        for text in (t.strip().lower() for t in texts):
            exact = [i for i in mine if i["text"].lower() == text]
            loose = [i for i in mine if text and _same_words(text, i["text"].lower())]
            for item in exact or loose[:1]:
                found[item["id"]] = item
        return list(found.values())

    async def set_done(self, ids: list[int], done: bool = True) -> None:
        await self._write(
            update(household_items)
            .where(household_items.c.id.in_(ids))
            .values(done=done)
        )

    async def toggle(self, item_id: int) -> None:
        await self._write(
            update(household_items)
            .where(household_items.c.id == item_id)
            .values(done=~household_items.c.done)
        )

    async def remove_items(self, ids: list[int]) -> None:
        await self._write(delete(household_items).where(household_items.c.id.in_(ids)))

    async def clear_done(self) -> None:
        await self._write(delete(household_items).where(household_items.c.done))

    # -- reminders and timers -------------------------------------------------
    async def add_reminder(
        self,
        user_id: UUID,
        *,
        text: str,
        kind: str,
        due: datetime,
        repeat: str,
        tz: str,
    ) -> int:
        rows = await self._write(
            reminders.insert()
            .values(
                user_id=user_id,
                text=text,
                kind=kind,
                due_at=due,
                repeat=repeat,
                timezone=tz,
            )
            .returning(reminders.c.id)
        )
        return rows[0]["id"]

    async def active_reminders(self, user_id: UUID) -> list[dict]:
        c = reminders.c
        return await self._all(
            select(c.id, c.text, c.kind, c.due_at, c.repeat)
            .where(c.user_id == user_id, c.active)
            .order_by(c.due_at)
        )

    async def cancel_reminder(self, user_id: UUID, reminder_id: int) -> bool:
        rows = await self._write(
            update(reminders)
            .where(
                reminders.c.id == reminder_id,
                reminders.c.user_id == user_id,
                reminders.c.active,
            )
            .values(active=False)
            .returning(reminders.c.id)
        )
        return bool(rows)

    async def take_due(self, user_id: UUID, now: datetime) -> list[dict]:
        """Due reminders to announce, claimed so two open devices don't both do it.
        One that no device confirms (`settle`) comes back after CLAIM_S."""
        c = reminders.c
        async with self._sm() as session, session.begin():
            due = (
                select(c.id)
                .where(
                    c.user_id == user_id,
                    c.active,
                    c.due_at <= now,
                    c.announced_at.is_(None)
                    | (c.announced_at < now - timedelta(seconds=CLAIM_S)),
                )
                .with_for_update(skip_locked=True)
            )
            rows = await session.execute(
                update(reminders)
                .where(c.id.in_(due))
                .values(announced_at=now)
                .returning(*c)
            )
            return sorted(
                (dict(r._mapping) for r in rows), key=lambda r: (r["due_at"], r["id"])
            )

    async def settle(self, user_id: UUID, reminder_id: int, now: datetime) -> None:
        """A device has announced it: finish it, or move a repeating one on."""
        c = reminders.c
        async with self._sm() as session, session.begin():
            row = (
                await session.execute(
                    select(reminders)
                    .where(c.id == reminder_id, c.user_id == user_id)
                    .where(c.active, c.announced_at.is_not(None))
                    .with_for_update()
                )
            ).first()
            if row is None:
                return
            # A timer is for the room; a reminder should find you wherever you are.
            await self._finish(session, row, now, to_phone=row.kind == "reminder")

    @staticmethod
    async def _finish(
        session: AsyncSession, row, now: datetime, *, to_phone: bool
    ) -> None:
        change: dict = {"announced_at": None}
        if row.repeat == "none":
            change["active"] = False
        else:
            change["due_at"] = next_occurrence(
                row.due_at, row.repeat, row.timezone, now
            )
        await session.execute(
            update(reminders).where(reminders.c.id == row.id).values(**change)
        )
        if to_phone:
            wanted = select(profiles.c.id, literal(phone_text(row, now), Text)).where(
                profiles.c.id == row.user_id, profiles.c.phone_alerts
            )
            await session.execute(
                phone_messages.insert().from_select(["user_id", "text"], wanted)
            )

    # -- the phone (workers/phone.py) -----------------------------------------
    async def hand_to_phone(
        self, now: datetime, grace_s: float, give_up_h: float
    ) -> int:
        """Due and said by no open Jarvis within `grace_s`: only the phone is left.
        Older than `give_up_h` is stale (the phone was just turned on, say): a
        repeating one skips ahead, any other still waits for a device."""
        c = reminders.c
        stale = now - timedelta(hours=give_up_h)
        async with self._sm() as session, session.begin():
            rows = (
                await session.execute(
                    select(reminders)
                    .join(profiles, profiles.c.id == c.user_id)
                    .where(profiles.c.phone_alerts, c.active)
                    .where(c.due_at <= now - timedelta(seconds=grace_s))
                    .where((c.due_at > stale) | (c.repeat != "none"))
                    .order_by(c.due_at)
                    .limit(50)
                    .with_for_update(of=reminders, skip_locked=True)
                )
            ).all()
            for row in rows:
                await self._finish(session, row, now, to_phone=row.due_at > stale)
        return len(rows)

    async def take_phone_messages(self, now: datetime, give_up_h: float) -> list[dict]:
        """Messages to try now. Each is put off first, so a crash can't loop on it."""
        c = phone_messages.c
        await self._write(
            delete(phone_messages).where(
                c.created_at < now - timedelta(hours=give_up_h)
            )
        )
        wait = func.least(30 * func.power(2, c.attempts), 600)
        rows = await self._write(
            update(phone_messages)
            .where(c.try_after <= now)
            .values(
                attempts=c.attempts + 1,
                try_after=now + func.make_interval(0, 0, 0, 0, 0, 0, wait),
            )
            .returning(c.id, c.text)
        )
        return sorted(rows, key=lambda r: r["id"])

    async def phone_message_sent(self, message_id: int) -> None:
        await self._write(
            delete(phone_messages).where(phone_messages.c.id == message_id)
        )

    # -- memories -------------------------------------------------------------
    async def memories(self, user_id: UUID) -> list[dict]:
        c = assistant_memories.c
        rows = await self._all(
            select(c.id, c.fact)
            .where(c.user_id == user_id)
            .order_by(c.id.desc())
            .limit(MAX_MEMORIES)
        )
        return rows[::-1]

    async def remember(self, user_id: UUID, fact: str) -> None:
        if fact.lower() in {m["fact"].lower() for m in await self.memories(user_id)}:
            return
        await self._write(
            assistant_memories.insert().values(user_id=user_id, fact=fact)
        )

    async def forget(self, user_id: UUID, about: str) -> list[str]:
        hits = [
            m
            for m in await self.memories(user_id)
            if _same_words(about.lower(), m["fact"].lower())
        ]
        if hits:
            await self._write(
                delete(assistant_memories).where(
                    assistant_memories.c.id.in_([m["id"] for m in hits])
                )
            )
        return [m["fact"] for m in hits]

    # -- conversation ---------------------------------------------------------
    async def add_turn(
        self, user_id: UUID, role: str, text: str, calls: list[dict] | None = None
    ) -> None:
        await self._write(
            assistant_turns.insert().values(
                user_id=user_id, role=role, text=text, calls=calls or []
            )
        )

    async def recent_turns(self, user_id: UUID, limit: int, hours: int) -> list[dict]:
        c = assistant_turns.c
        rows = await self._all(
            select(c.id, c.role, c.text, c.calls)
            .where(c.user_id == user_id)
            .where(c.ts > func.now() - timedelta(hours=hours))
            .order_by(c.id.desc())
            .limit(limit)
        )
        rows.reverse()
        while rows and rows[0]["role"] == "assistant":  # its question was cut off
            rows.pop(0)
        return rows

    # -- documents ------------------------------------------------------------
    async def documents(self, user_id: UUID) -> list[dict]:
        c = assistant_documents.c
        return await self._all(
            select(c.id, c.title)
            .where(c.user_id == user_id)
            .order_by(c.updated_at.desc())
            .limit(50)
        )

    async def document(self, user_id: UUID, document_id: int) -> dict | None:
        c = assistant_documents.c
        rows = await self._all(
            select(c.id, c.title, c.body).where(
                c.user_id == user_id, c.id == document_id
            )
        )
        return rows[0] if rows else None

    async def save_document(
        self, user_id: UUID, title: str, body: str, document_id: int | None = None
    ) -> int:
        t = assistant_documents
        if document_id is not None:
            stmt = (
                update(t)
                .where(t.c.id == document_id, t.c.user_id == user_id)
                .values(title=title, body=body, updated_at=func.now())
            )
        else:
            stmt = t.insert().values(user_id=user_id, title=title, body=body)
        return (await self._write(stmt.returning(t.c.id)))[0]["id"]


_FILLER = {"the", "a", "an", "some", "of", "my", "that", "about", "i", "to", "is"}


def _words(text: str) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[a-z0-9']+", text) if w not in _FILLER}


def _same_words(spoken: str, stored: str) -> bool:
    """Every meaningful spoken word appears in the stored text ("dentist" finds
    "call the dentist")."""
    words = _words(spoken)
    return bool(words) and words <= _words(stored)
