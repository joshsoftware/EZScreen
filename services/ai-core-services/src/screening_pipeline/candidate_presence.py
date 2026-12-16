"""Which interview sessions have a participant (the candidate) in the meeting.

Attendee reports participants already in the call the moment the bot joins,
often before the interview runtime for that session exists, so joins are
remembered here and read when the runtime starts.
"""

from __future__ import annotations

import re

_present_sessions: set[str] = set()

# AI note-takers that people's calendars send into every meeting. One joined
# seconds before our bot, which took it for the candidate and started the
# interview in an empty meeting; the real candidate came 2 minutes later.
_NOTETAKER_NAME = re.compile(
    r"fireflies|read\.ai|otter\.ai|otter assistant|fathom|tl;dv|\btldv\b|"
    r"note ?taker|meetgeek|avoma|supernormal|sembly|circleback|bluedot|krisp|"
    r"meeting (notes|recorder|assistant)",
    re.IGNORECASE,
)


def is_notetaker(participant_name: object) -> bool:
    """A participant name that belongs to a meeting note-taker bot."""
    return isinstance(participant_name, str) and bool(_NOTETAKER_NAME.search(participant_name))


def mark_candidate_joined(session_id: str) -> None:
    _present_sessions.add(str(session_id))


def is_candidate_present(session_id: str) -> bool:
    return str(session_id) in _present_sessions


def forget_session(session_id: str) -> None:
    _present_sessions.discard(str(session_id))
