"""Pure helpers for filtering STT noise / Whisper hallucinations."""

from __future__ import annotations

import re

# Common Whisper hallucinations from silence / background noise
WHISPER_HALLUCINATIONS = frozenset({
    "thank you",
    "thanks",
    "you",
    "yeah",
    "thank you for watching",
    "thanks for watching",
    "subscribe",
})


def is_probable_hallucination(transcript: str, *, min_length: int = 2) -> bool:
    """Return True if transcript looks like noise or a known Whisper hallucination."""
    cleaned = transcript.strip().lower()
    cleaned = re.sub(r"[^\w\s]", "", cleaned)
    return cleaned in WHISPER_HALLUCINATIONS or len(cleaned) < min_length


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower().replace("’", "'"))


# Whisper sometimes "transcribes" its prompt instead of the audio. A copy of
# four or more words of the question is that, not an answer; shorter overlaps
# ("inner join") can be real answers.
_MIN_PROMPT_ECHO_WORDS = 4


def is_stt_prompt_echo(transcript: str, prompt: str | None) -> bool:
    """True if Whisper returned prompt text instead of the candidate's speech.

    Covers the old "Key terms: ..." hint ("Key terms, 404, Not Found.",
    "Key term, def.") and copies of the question itself (Bug 55).
    """
    words = _words(transcript)
    if not words:
        return False
    if words[:2] in (["key", "terms"], ["key", "term"]):
        return True
    if not prompt or len(words) < _MIN_PROMPT_ECHO_WORDS:
        return False
    return f" {' '.join(words)} " in f" {' '.join(_words(prompt))} "


# A transcript ending on one of these is a sentence the candidate hasn't
# finished ("...the third point is", "...and", "uh").
_CONTINUATION_WORDS = frozenset({
    "a", "an", "the", "and", "or", "but", "so", "because", "since", "if",
    "then", "also", "like", "is", "are", "was", "were", "be", "of", "to",
    "for", "with", "in", "on", "at", "by", "from", "that", "which", "where",
    "when", "while", "as", "than", "first", "second", "third", "next",
    "point", "example", "means", "uh", "um", "uhh", "umm", "er", "ah",
})


# An answer this long without closing punctuation was cut off mid-sentence.
_MIN_UNPUNCTUATED_ANSWER_WORDS = 5


def looks_unfinished(transcript: str) -> bool:
    """True if the answer so far stops mid-sentence.

    Whisper ends a finished sentence with a full stop / question mark, so
    text without one was cut off while the candidate paused to think ("...the
    purpose of the Starter Parent is to provide"): 8 of one candidate's 15
    answers ended that way and the bot moved on mid-answer (Dec 16).
    """
    text = transcript.strip()
    if not text:
        return False
    if text.endswith((",", "...", "…", "-")):
        return True
    words = re.findall(r"[a-z']+", text.lower())
    # Short replies ("Okay", "Yes sure") are complete without punctuation.
    if len(words) >= _MIN_UNPUNCTUATED_ANSWER_WORDS and not text.rstrip(
        "\"'”’)]"
    ).endswith((".", "?", "!")):
        return True
    return bool(words) and words[-1] in _CONTINUATION_WORDS


# Short replies asking to skip the question. Only checked on short
# transcripts, so an answer that merely contains "pass" or "don't know"
# ("Java is pass by value", "I don't know exactly, but...") isn't a skip.
_SKIP_PATTERNS = re.compile(
    r"\bskip\b|\bnext question\b|\bmove on\b|\b(?:i'?ll|i will|i) pass\b"
    r"|\bpass on (?:this|that)\b|\b(?:don'?t|do not) know\b|\bno idea\b"
    r"|\b(?:can'?t|cannot) answer\b"
)
_MAX_SKIP_REQUEST_WORDS = 8


def is_skip_request(transcript: str) -> bool:
    """True if the candidate is asking to skip rather than answering."""
    text = transcript.strip().lower().replace("’", "'")
    words = re.findall(r"[a-z']+", text)
    return 0 < len(words) <= _MAX_SKIP_REQUEST_WORDS and bool(_SKIP_PATTERNS.search(text))


# Short replies asking to hear the same question again. Only checked on short
# transcripts, so an answer that merely contains "repeat" is not a request.
_REPEAT_PATTERNS = re.compile(
    r"\b(?:please |can you |could you |would you )?repeat(?: the| that| this| it| your)? question\b"
    r"|\b(?:please |can you |could you |would you )?repeat (?:that|it|this|again)\b"
    r"|\bplease repeat\b|\brepeat please\b"
    r"|\bsay (?:that|it|the question) again\b"
    r"|\bask (?:that|it|the question) again\b"
    r"|\bone more time\b|\bcome again\b"
    r"|\b(?:didn'?t|did not|couldn'?t|could not) (?:hear|catch)\b"
    r"|\b(?:can'?t|cannot) hear\b"
    r"|\bwhat was the question\b|\bwhat'?s the question\b"
    r"|\brepeat[.!?]?\s*$"
)
_MAX_REPEAT_REQUEST_WORDS = 16


def is_repeat_request(transcript: str) -> bool:
    """True if the candidate is asking to hear the current question again."""
    text = transcript.strip().lower().replace("’", "'")
    words = re.findall(r"[a-z']+", text)
    return 0 < len(words) <= _MAX_REPEAT_REQUEST_WORDS and bool(_REPEAT_PATTERNS.search(text))
