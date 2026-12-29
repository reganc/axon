"""cloud.py — is Claude usable right now, and may this caller use anything else?

Two facts every model call site needs, kept in one place:

- `CloudHealth`: whether the Anthropic key works. A revoked key used to cost a
  failed request per call and then answer with the test double ("OK").
- `child_session`: set while serving a child profile. The shared local model is
  an *abliterated* build: its refusals were removed on purpose. Tested with a
  strict child prompt it still called chloramine gas "safe in small amounts" and
  coached a child past parental controls (2026-12-29). No prompt fixes that, so
  a child's words never reach it: Claude answers, or nobody does.
"""

from __future__ import annotations

import asyncio
import logging
import time
from contextvars import ContextVar

from .config import Settings, get_settings
from .errors import DomainError

log = logging.getLogger("axon.cloud")

# Tasks inherit it: asyncio.create_task copies the context it is created in.
child_session: ContextVar[bool] = ContextVar("axon_child_session", default=False)

CHILD_UNAVAILABLE = (
    "I can't talk right now, because the brain I use with you isn't connected. "
    "Could you ask a grown-up to check my Claude key?"
)


class ModelUnavailable(DomainError):
    """No model this caller is allowed to use can answer."""

    status = 503


class CloudHealth:
    """Cached check of the Anthropic key. The probe lists models: free, no tokens."""

    def __init__(self, settings: Settings | None = None, probe=None) -> None:
        self._s = settings or get_settings()
        self._probe = probe or self._list_models
        self._ok: bool | None = None
        self._until = 0.0
        self._lock = asyncio.Lock()

    async def available(self) -> bool:
        if not self._s.anthropic_api_key:
            return False
        async with self._lock:
            if self._ok is None or time.monotonic() >= self._until:
                try:
                    await self._probe()
                    self._set(True)
                except Exception as exc:  # noqa: BLE001 - any failure means "not now"
                    log.warning("Claude is unavailable: %s", type(exc).__name__)
                    self._set(False)
            return bool(self._ok)

    def failed(self, exc: Exception) -> None:
        """A real call just failed. Unless the request itself was at fault (400,
        413…), stop sending more until the next probe."""
        status = getattr(exc, "status_code", None)
        if status in (400, 404, 413, 422):
            log.error("Claude refused a request (%s): %s", status, type(exc).__name__)
            return
        self._set(False)

    def _set(self, ok: bool) -> None:
        self._ok = ok
        ttl = self._s.cloud_probe_ok_s if ok else self._s.cloud_probe_down_s
        self._until = time.monotonic() + ttl

    async def _list_models(self) -> None:
        import anthropic

        async with anthropic.AsyncAnthropic(
            api_key=self._s.anthropic_api_key, timeout=5.0, max_retries=0
        ) as client:
            await client.models.list(limit=1)
