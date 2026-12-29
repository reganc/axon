"""speech.py — text rules for a voice: what is said, and what may be claimed.

No model here. `Sentences` turns a token stream into speakable sentences;
`claims_action` spots "I've added…" so the turn loop can check that something was
really done before it is said out loud.
"""

from __future__ import annotations

import re
from typing import Literal

_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_CITATION = re.compile(r"\[[A-Za-z]?\d+\]")
_URL = re.compile(r"https?://\S+")
_LEAD = re.compile(r"(?m)^\s*(?:[-*+•>]+|#{1,6}|\d+[.)])\s+")
_MARKS = re.compile(r"[*_`#|~]+")
_EMOJI = re.compile("[\U0001f000-\U0001faff\u2600-\u27bf\u2b00-\u2bff\ufe0f\u200d]")
_SPACES = re.compile(r"\s+")

# A sentence ends at .!? followed by space, or at a line break. Not after a
# single initial or a common abbreviation, and never inside "3.5".
_END = re.compile(r"(?<=[.!?])[\"')\]]?\s+|\n+")
_ABBREVIATION = re.compile(r"\b(?:Mr|Mrs|Ms|Dr|St|vs|etc|e\.g|i\.e|[A-Z])\.$")


def speakable(text: str) -> str:
    """Strip markup a voice would read out as symbols."""
    text = _LINK.sub(r"\1", text)
    text = _URL.sub("", _CITATION.sub("", text))
    text = _MARKS.sub("", _LEAD.sub("", text))
    text = _SPACES.sub(" ", _EMOJI.sub("", text)).strip()
    return re.sub(r"\s+([.,!?;:])", r"\1", text)


class Sentences:
    """Feed text as it streams; get whole sentences back as they complete."""

    def __init__(self) -> None:
        self._buf = ""

    def feed(self, text: str) -> list[str]:
        self._buf += text
        out: list[str] = []
        start = 0
        for m in _END.finditer(self._buf):
            piece = self._buf[start : m.start()]
            if "\n" not in m.group() and _ABBREVIATION.search(piece):
                continue
            out.append(piece)
            start = m.end()
        self._buf = self._buf[start:]
        return [s for s in map(speakable, out) if s]

    def flush(self) -> list[str]:
        rest, self._buf = speakable(self._buf), ""
        return [rest] if rest else []


_DONE = (
    r"(?:added|set|saved|created|removed|deleted|cancell?ed|checked off|crossed off|"
    r"marked|scheduled|started|restarted|paused|resumed|remembered|written|drafted|"
    r"updated|put|noted|turned|ordered|booked|called|emailed|texted|opened)"
)
_ACTION = re.compile(
    rf"\bI(?:'ve| have|'ll have)?(?: just| now| also)? {_DONE}\b"
    r"|\bI(?:'ll| will) (?:remind|let you know|remember|add|set|cancel|open)\b"
    r"|\b(?:let's|I'm|I am) open(?:ing)?\b"
    r"|\byou(?:'ll| will) (?:be reminded|get a reminder|hear from me)\b"
    r"|\byou(?:'re| are) now remembered\b",
    re.IGNORECASE,
)
# "The timer is set": about something Jarvis keeps, so not "steam is turned into…".
_STATE = re.compile(
    rf"\b(?:(?:has|have) been|is|are|'s|'re)(?: now| all| already)? "
    rf"(?:{_DONE}\b|on (?:the|your) .*\blist\b)",
    re.IGNORECASE,
)
_OURS = re.compile(
    r"\b(?:lists?|reminders?|timers?|alarms?|documents?|lesson|calendar|appointment|"
    r"lights?|thermostat|locks?|app|now)\b|\brestarted\b|\bresumed\b",
    re.IGNORECASE,
)


def claims(sentence: str) -> Literal["action", "state", None]:
    """What a sentence says was done. "action": Jarvis did or will do it ("I've
    added milk"). "state": it is so ("your timer is set"), which reading a list
    also establishes. None: nothing that needs a tool behind it."""
    text = sentence.replace("’", "'")
    if _ACTION.search(text):
        return "action"
    return "state" if _STATE.search(text) and _OURS.search(text) else None


_WAKE_LEAD = re.compile(
    r"^\W*(?:(?:hey|hi|ok|okay)\W+)?(?:jarvis|jervis|jarvus)\b\W*", re.IGNORECASE
)
_STOP = re.compile(
    r"^(?:(?:ok(?:ay)?|no|please)\W+)*(?:stop(?: (?:talking|it|that))?|be quiet|quiet|"
    r"shush|never ?mind|cancel|that'?s (?:all|it|enough)|"
    r"(?:no )?thank(?:s| you)(?: jarvis)?|good ?bye|bye)\W*$",
    re.IGNORECASE,
)


def strip_wake(text: str) -> str:
    return _WAKE_LEAD.sub("", text).strip()


def is_stop(text: str) -> bool:
    """A request to stop talking, or a goodbye: nothing to answer. (Whisper also
    writes "Thank you." for background noise.)"""
    return bool(_STOP.match(text.strip()))
