"""profiles.py — the people in the household, each with a PIN.

A PIN is short, so the hash alone can't protect it: wrong guesses are counted in
the database and lock the profile for a while. The attempt is recorded before the
PIN is checked, so parallel guesses can't slip under the limit.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi.concurrency import run_in_threadpool
from sqlalchemy import Integer, case, cast, delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ...config import Settings, get_settings
from ...errors import AuthError, ConflictError, ForbiddenError
from ...ports import Principal, Profile, ProfileKind
from ...tables import phone_messages, profiles, users

_SETUP_LOCK = 0x41584F4E  # advisory-lock key: only one "first profile" can win


PHONE_TAKEN = "that phone already gets someone else's reminders"


class LockedError(AuthError):
    status = 429


def hash_pin(pin: str) -> str:
    salt = os.urandom(16)
    return f"{salt.hex()}${_scrypt(pin, salt).hex()}"


def _scrypt(pin: str, salt: bytes) -> bytes:
    return hashlib.scrypt(pin.encode(), salt=salt, n=2**14, r=8, p=1)


def pin_matches(pin: str, stored: str) -> bool:
    salt, digest = stored.split("$", 1)
    return hmac.compare_digest(_scrypt(pin, bytes.fromhex(salt)).hex(), digest)


class Profiles:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        settings: Settings | None = None,
    ) -> None:
        self._sm = sessionmaker
        self._s = settings or get_settings()

    async def list_all(self) -> list[Profile]:
        async with self._sm() as session:
            rows = await session.execute(
                select(profiles.c.id, profiles.c.name, profiles.c.kind).order_by(
                    profiles.c.created_at
                )
            )
            return [Profile(**r._mapping) for r in rows]

    async def get(self, profile_id: UUID) -> Profile | None:
        async with self._sm() as session:
            row = (
                await session.execute(
                    select(profiles.c.id, profiles.c.name, profiles.c.kind).where(
                        profiles.c.id == profile_id
                    )
                )
            ).first()
        return Profile(**row._mapping) if row else None

    async def create(
        self, name: str, kind: ProfileKind, pin: str, *, by: Principal | None
    ) -> Profile:
        """The first profile sets the household up and must be an adult; after
        that only a signed-in adult adds people."""
        pid = uuid4()
        hashed = await run_in_threadpool(hash_pin, pin)  # slow on purpose
        async with self._sm() as session, session.begin():
            await session.execute(
                text("SELECT pg_advisory_xact_lock(:k)"), {"k": _SETUP_LOCK}
            )
            count = await session.scalar(select(func.count()).select_from(profiles))
            if count and (by is None or by.profile != "adult"):
                raise ForbiddenError("only a signed-in adult can add a profile")
            if not count and kind != "adult":
                raise ConflictError("the first profile must be an adult")
            await session.execute(
                pg_insert(users).values(id=pid).on_conflict_do_nothing()
            )
            try:
                await session.execute(
                    profiles.insert().values(
                        id=pid, name=name, kind=kind, pin_hash=hashed
                    )
                )
            except IntegrityError as exc:
                raise ConflictError(f"there is already a profile named {name}") from exc
        return Profile(id=pid, name=name, kind=kind)

    async def phone_alerts(self, profile_id: UUID) -> bool:
        async with self._sm() as session:
            return bool(
                await session.scalar(
                    select(profiles.c.phone_alerts).where(profiles.c.id == profile_id)
                )
            )

    async def phone_is_free(self, profile_id: UUID) -> bool:
        """Nobody else's reminders go to the phone."""
        async with self._sm() as session:
            other = await session.scalar(
                select(profiles.c.id).where(
                    profiles.c.phone_alerts, profiles.c.id != profile_id
                )
            )
        return other is None

    async def set_phone_alerts(self, profile_id: UUID, on: bool) -> None:
        async with self._sm() as session, session.begin():
            if not on:  # nor anything still waiting to go
                await session.execute(
                    delete(phone_messages).where(phone_messages.c.user_id == profile_id)
                )
            try:
                await session.execute(
                    update(profiles)
                    .where(profiles.c.id == profile_id, profiles.c.kind == "adult")
                    .values(phone_alerts=on)
                )
            except IntegrityError as exc:
                raise ConflictError(PHONE_TAKEN) from exc

    async def verify(self, profile_id: UUID, pin: str) -> Profile:
        now = datetime.now(UTC)
        limit = self._s.pin_max_attempts
        attempt = profiles.c.failed_attempts + 1
        # Each lockout in a row lasts twice as long, up to an hour, so a 4-digit
        # PIN takes months to guess instead of days.
        minutes = func.least(
            self._s.pin_lockout_min * func.power(2, attempt / limit - 1), 60
        )
        lock_until = now + func.make_interval(0, 0, 0, 0, 0, cast(minutes, Integer))
        async with self._sm() as session, session.begin():
            row = (
                await session.execute(
                    update(profiles)
                    .where(profiles.c.id == profile_id)
                    .where(
                        profiles.c.locked_until.is_(None)
                        | (profiles.c.locked_until <= now)
                    )
                    .values(
                        failed_attempts=attempt,
                        locked_until=case((attempt % limit == 0, lock_until)),
                    )
                    .returning(profiles.c.name, profiles.c.kind, profiles.c.pin_hash)
                )
            ).first()
        if row is None:
            if await self.get(profile_id) is None:
                raise AuthError("wrong PIN")
            raise LockedError("too many wrong PINs; try again in a while")
        if not await run_in_threadpool(pin_matches, pin, row.pin_hash):
            raise AuthError("wrong PIN")
        async with self._sm() as session, session.begin():
            await session.execute(
                update(profiles)
                .where(profiles.c.id == profile_id)
                .values(failed_attempts=0, locked_until=None)
            )
        return Profile(id=profile_id, name=row.name, kind=row.kind)
