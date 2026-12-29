"""lookups.py — questions about how things are right now.

A small model asked "what's on the shopping list?" will happily make one up
instead of calling read_lists. For these questions the server runs the tool
itself before the model says a word, so the answer starts from the real data.
Every tool named here only reads; a needless match costs one lookup.
"""

from __future__ import annotations

import re

_ASKS = re.compile(
    r"\?|^\W*(?:what|which|how|is|are|do|does|did|will|any|anything|check|read|show|"
    r"tell|give|list|when|should|can|could)\b",
    re.IGNORECASE,
)
_DAY = re.compile(
    r"\b(?:today|tonight|tomorrow|(?:this |next )?week(?:end)?|"
    r"(?:mon|tues|wednes|thurs|fri|satur|sun)day)\b",
    re.IGNORECASE,
)


def _topic(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


_TOPICS = (
    (
        "app_status",
        _topic(
            r"\b(?:my|our|the|all) (?:\w+ )?(?:apps|servers|services|systems)\b.*"
            r"\b(?:doing|running|up|down|ok|okay|fine|healthy|working|status|wrong|"
            r"problems?|issues?|broken|online|offline)\b"
            r"|\b(?:how|check|status|wrong|problems?|issues?|anything|down)\b.*"
            r"\b(?:my|our|the) (?:\w+ )?(?:apps|servers|services|systems)\b"
            # One app by name. "Is Grandma okay?" matches too, and only costs a look.
            r"|^\W*(?:is|has) (?!it\b|that\b|this\b|there\b|he\b|she\b)(?:\w+ ){1,3}?"
            r"(?:doing|running|up|down|ok|okay|fine|healthy|working|crashed|broken|"
            r"online|offline|responding)\b(?: (?:ok|okay|fine|again|now|right now|today))?\W*$"
            r"|^\W*(?:how'?s|how is) (?!it\b|that\b|this\b|he\b|she\b)(?:\w+ ){1,3}?"
            r"(?:doing|running)\b"
        ),
    ),
    (
        "read_lists",
        _topic(
            r"\b(?:on|in|read|show|check|see) (?:\w+ ){0,3}?"
            r"(?:my|our|the) (?:[\w-]+ ){0,2}lists?\b"
            r"|\bwhat(?:'?s| is) (?:my|our) (?:[\w-]+ ){0,2}list\b"
            r"|\bwhat (?:do|did) (?:we|i) (?:need|have) (?:to (?:buy|get)|from the)\b"
        ),
    ),
    (
        "list_reminders",
        _topic(
            r"\b(?:what|which|any|my|show|list|read)\b.*\b(?:reminders|timers|alarms)\b"
            r"|\bhow (?:much time|long|much longer)\b.*\b(?:timer|left)\b"
        ),
    ),
    (
        "get_weather",
        _topic(
            r"\b(?:the|today'?s|tomorrow'?s) (?:weather|forecast)\b"
            r"|\b(?:weather|forecast) (?:today|tonight|tomorrow|this|for|on|like)\b"
            r"|\b(?:will|going to|gonna|is) (?:it )?(?:be )?(?:rain|snow|storm|hot|cold|"
            r"warm|raining|snowing)\w*\b.*"
            r"|\b(?:need|take|bring|wear) (?:an? |my )?(?:umbrella|coat|jacket)\b"
        ),
    ),
    (
        "daily_briefing",
        _topic(
            r"\bmy (?:day|schedule|calendar|agenda|appointments)\b|\bmy briefing\b"
            r"|\bon (?:the|my|our) calendar\b"
            r"|\bwhat(?:'?s| is| do (?:i|we) have)(?: \w+){0,2} (?:on|planned|scheduled|"
            r"happening|coming up)(?: for)? (?:today|tonight|tomorrow|this week)\b"
        ),
    ),
)
# Changing something is the model's job, and its tool reports the new state.
_CHANGES = re.compile(
    r"^\W*(?:please |can you |could you |will you )*(?:add|put|remove|delete|take|clear|"
    r"set|remind|cancel|cross|mark|start|restart|teach|write|draft|design)\b",
    re.IGNORECASE,
)
_LASTING = re.compile(r"\b(?:remember|forget|restart|run)\b", re.IGNORECASE)


_POLITE = (
    r"^\W*(?:(?:please|jarvis|ok|okay|hey|can you|could you|will you|would you)\W+)*"
)
_COMMAND = re.compile(
    _POLITE
    + r"(?:(?:set|start|cancel|stop|delete)\b.*\b(?:timers?|alarms?|reminders?)\b"
    r"|remind me (?:to|at|in|on|every|tomorrow|tonight|next|about)\b"
    r"|(?:add|put|remove|delete|take|cross|check)\b.*\blists?\b)",
    re.IGNORECASE,
)


def is_command(request: str) -> bool:
    """An order that only a tool can carry out: a timer, reminder or list."""
    return bool(_COMMAND.search(request.replace("’", "'")))


def lookups(request: str) -> list[tuple[str, dict]]:
    """(tool, arguments) to run before answering `request`, usually none."""
    text = request.replace("’", "'")
    if _CHANGES.search(text) or not _ASKS.search(text):
        return []
    found = [tool for tool, pattern in _TOPICS if pattern.search(text)]
    if _LASTING.search(text):  # refused in a turn that has read outside text
        found = [tool for tool in found if tool != "daily_briefing"]
    day = _DAY.search(text)
    return [
        (
            tool,
            {"day": day.group() if day else "today"} if tool == "get_weather" else {},
        )
        for tool in found
    ]
