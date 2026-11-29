"""Per-meeting state and wake-phrase parsing."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .brain import ClaudeSession
    from .redact import Redactor

_VIEW_PHRASES = re.compile(
    r"^(?:what do you think|what'?s your (?:view|take|opinion)|share your (?:view|views|thoughts|take)|"
    r"your (?:view|take|thoughts)|thoughts|any thoughts|weigh in|give us your (?:view|take))\W*$",
    re.IGNORECASE,
)
_STOP_PHRASES = re.compile(r"^(?:stop|stop talking|quiet|shut up|enough|that'?s enough|thanks,? stop)\W*$",
                           re.IGNORECASE)
_LEADERS = r"(?:hey|hi|ok|okay|so|yo|right|and)\s*,?\s*"


@dataclass
class Wake:
    kind: str          # "question" | "view" | "stop" | "armed"
    question: str = ""


def parse_wake(text: str, wake_words: list[str]) -> Wake | None:
    """'Bananas, what do you think about retainers?' -> Wake('question', 'what do you think about retainers?').
    Only fires when the wake word starts the sentence, so 'we sell bananas' never triggers it."""
    clean = text.strip()
    words = sorted({w.strip().lower() for w in wake_words if w.strip()}, key=len, reverse=True)
    names = "|".join(re.escape(w).replace(r"\ ", r"\s+") + r"(?:'?s|z)?" for w in words)
    m = re.match(rf"^\W*(?:{_LEADERS})?(?:{names})\b[\s,.!?:;-]*(.*)$", clean, re.IGNORECASE | re.S)
    if not m:
        return None
    rest = m.group(1).strip()
    if not rest or len(rest.split()) <= 1 and not _STOP_PHRASES.match(rest):
        return Wake("armed")
    if _STOP_PHRASES.match(rest):
        return Wake("stop")
    if _VIEW_PHRASES.match(rest):
        return Wake("view")
    return Wake("question", rest)


@dataclass
class Meeting:
    id: int
    guild_name: str
    voice_channel: str
    text_channel_id: str | None
    redactor: "Redactor"
    started: float = field(default_factory=time.time)
    participants: dict[str, str] = field(default_factory=dict)   # user id -> Discord name
    last_sent_utterance: int = 0     # last utterance id already shown to Claude Code
    session: "ClaudeSession | None" = None
    armed: dict[str, float] = field(default_factory=dict)        # user id -> time they said just "Bananas"
    memory_sent: bool = False        # past-meeting memory included in the first question
    notice_given: bool = False       # transcription notice already posted for the people at the start
    ended: bool = False
    # Answers to "what do you think?" come from a second, deeper model with its own conversation.
    view_session: "ClaudeSession | None" = None
    view_last_sent: int = 0
    view_disabled: bool = False      # the deeper model isn't available: use the live one
    # Long calls: a rolling summary of everything older than the last few minutes.
    summary: str = ""
    summary_upto: int = 0            # last utterance id the summary covers
    line_vecs: dict = field(default_factory=dict)   # utterance id -> vector, for finding earlier lines
    vec_upto: int = 0
    background: list = field(default_factory=list)  # tasks to cancel when the meeting ends
