"""python -m app.workers — every background job in one process."""

from __future__ import annotations

import asyncio
import logging

from . import librarian, phone


async def _run() -> None:
    await asyncio.gather(librarian.run_forever(), phone.run_forever())


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    # Every poll would be a line, and reminders are nobody else's business.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        pass
