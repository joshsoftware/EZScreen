"""Pipecat STT adapters: Whisper over an OpenAI-style API (Groq), or Sarvam.

STT_PROVIDER picks one (see create_stt_service). Both share the retry and
failure handling, so a lost answer is never blamed on the candidate.
"""

from __future__ import annotations

import asyncio
import io
import json
import re
import wave
from datetime import datetime, timezone
from typing import AsyncGenerator, Callable

import httpx
import numpy as np
from pipecat.frames.frames import Frame, TranscriptionFrame
from pipecat.services.stt_service import SegmentedSTTService

from src.core.config import settings
from src.core.logger import logger

MIN_ANSWER_SECONDS = 0.25
# Whisper only reads the last ~224 tokens of a prompt.
MAX_PROMPT_CHARS = 800


WHISPER_TIMEOUT_SECONDS = 10.0
WHISPER_ATTEMPTS = 3
# Wait before retrying a rate-limited (429) request: the provider's
# Retry-After, capped so the candidate isn't left waiting mid-conversation.
RATE_LIMIT_DEFAULT_WAIT_SECONDS = 1.0
RATE_LIMIT_MAX_WAIT_SECONDS = 2.0
# Whisper's own signals that a segment is not real speech (the thresholds
# OpenAI's reference decoder uses). Dropping these removes invented text
# like "See you on the next slide." from noise or near-silence.
NO_SPEECH_PROB_MAX = 0.6
AVG_LOGPROB_MIN = -1.0
COMPRESSION_RATIO_MAX = 2.4
# Low-probability segments with at least this many words are kept.
MIN_DOUBTFUL_WORDS_KEPT = 4


def _confident_text(body: dict) -> str:
    """Transcript text without the segments Whisper itself doubts."""
    segments = body.get("segments")
    if not isinstance(segments, list) or not segments:
        return str(body.get("text") or "").strip()
    kept = []
    for segment in segments:
        if not isinstance(segment, dict):
            continue
        text = str(segment.get("text") or "")
        silent = float(segment.get("no_speech_prob") or 0.0) > NO_SPEECH_PROB_MAX
        # Low probability drops only short fragments ("you", "mumble"). A long
        # low-probability segment is real speech that was hard to transcribe
        # (a noisy mic, an accent); dropping it lost a whole 17-second answer.
        doubtful_fragment = (
            float(segment.get("avg_logprob") or 0.0) < AVG_LOGPROB_MIN
            and len(re.findall(r"[a-z0-9]+", text.lower())) < MIN_DOUBTFUL_WORDS_KEPT
        )
        # Highly repetitive text is Whisper looping on noise.
        looping = float(segment.get("compression_ratio") or 0.0) > COMPRESSION_RATIO_MAX
        if silent or doubtful_fragment or looping:
            logger.info(
                "Dropped low-confidence STT segment",
                extra={
                    "text": str(segment.get("text") or "")[:80],
                    "no_speech_prob": segment.get("no_speech_prob"),
                    "avg_logprob": segment.get("avg_logprob"),
                },
            )
            continue
        kept.append(str(segment.get("text") or "").strip())
    return " ".join(part for part in kept if part).strip()


def _retry_after_seconds(response: httpx.Response) -> float:
    try:
        wait = float(response.headers.get("retry-after", RATE_LIMIT_DEFAULT_WAIT_SECONDS))
    except (TypeError, ValueError):
        wait = RATE_LIMIT_DEFAULT_WAIT_SECONDS
    return min(max(wait, 0.0), RATE_LIMIT_MAX_WAIT_SECONDS)


def _echoes_prompt(transcript: str, prompt: str) -> bool:
    """Whisper sometimes returns (part of) its prompt for silence or noise."""
    words = re.findall(r"[a-z0-9]+", transcript.lower())
    if len(words) < 4:
        return False
    return " ".join(words) in " ".join(re.findall(r"[a-z0-9]+", prompt.lower()))


class _TranscriptionFailed(Exception):
    """The provider could not transcribe a segment, even after retries."""

    def __init__(self, status_code: int | None):
        super().__init__(status_code)
        self.status_code = status_code


async def _post_with_retries(
    *, url: str, files: dict, data: dict, headers: dict, label: str, timeout: float
) -> dict:
    """The provider's JSON answer. Retries timeouts, 5xx and 429 (rate
    limited); anything else (a bad key, Sarvam's 402 "credits used up")
    fails at once with _TranscriptionFailed."""
    for attempt in range(1, WHISPER_ATTEMPTS + 1):
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(url, files=files, data=data, headers=headers)
                response.raise_for_status()
                return response.json()
        except Exception as error:
            # Timeouts carry no message, so log the type as well.
            status_code = (
                error.response.status_code if isinstance(error, httpx.HTTPStatusError) else None
            )
            # 429: the STT provider is rate limiting; dropping the segment
            # loses the candidate's answer, so wait briefly and retry.
            retryable = isinstance(error, (httpx.TimeoutException, httpx.TransportError)) or (
                status_code is not None and (status_code >= 500 or status_code == 429)
            )
            will_retry = retryable and attempt < WHISPER_ATTEMPTS
            logger.error(
                f"Pipecat {label} transcription failed",
                extra={
                    "error": repr(error),
                    "status_code": status_code,
                    "attempt": attempt,
                    "will_retry": will_retry,
                },
            )
            if not will_retry:
                raise _TranscriptionFailed(status_code) from error
            if status_code == 429:
                await asyncio.sleep(_retry_after_seconds(error.response))
    raise _TranscriptionFailed(None)


class WhisperHttpSTTService(SegmentedSTTService):
    """Transcribe finalized audio segments using the existing Whisper endpoint."""

    def __init__(
        self,
        *,
        sample_rate: int = 24000,
        prompt_provider: Callable[[], str | None] | None = None,
        failure_listener: Callable[[int | None], None] | None = None,
    ):
        super().__init__(audio_passthrough=False, sample_rate=sample_rate)
        # Told when a segment of candidate speech could not be transcribed
        # (e.g. the provider's daily quota ran out: 429), so the interview
        # doesn't blame the candidate for "silence" it simply couldn't hear.
        self._failure_listener = failure_listener
        # Context for the answer being transcribed (the current question and
        # its expected keywords), so Whisper spells technical terms right:
        # "ConcurrentHashMap" was coming back as "Concrete Hotsmap".
        self._prompt_provider = prompt_provider

    def _prompt(self) -> str | None:
        if self._prompt_provider is None:
            return None
        try:
            prompt = (self._prompt_provider() or "").strip()
        except Exception:
            return None
        return prompt[-MAX_PROMPT_CHARS:] or None

    @property
    def wants_wav_segments(self) -> bool:
        """Whisper receives a WAV upload generated by SegmentedSTTService."""
        return True

    def _too_short(self, audio: bytes) -> bool:
        # Do not discard short, valid screening answers such as "yes", a
        # technology name, or a concise clarification. Pipecat appends trailing
        # silence to completed segments, so this only filters near-empty noise.
        sample_rate = self.sample_rate or self._init_sample_rate or 16000
        min_bytes = int(sample_rate * 2 * MIN_ANSWER_SECONDS)
        if len(audio) < min_bytes:
            logger.info(
                "Ignoring near-empty candidate audio segment",
                extra={"audio_bytes": len(audio), "minimum_bytes": min_bytes},
            )
            return True
        return False

    def _report_failure(self, status_code: int | None) -> None:
        if self._failure_listener is None:
            return
        try:
            self._failure_listener(status_code)
        except Exception:
            logger.exception("STT failure listener raised")

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame | None, None]:
        if self._too_short(audio):
            return

        headers = {"Authorization": f"Bearer {settings.whisper_api_key}"}
        files = {"file": ("audio.wav", audio, "audio/wav")}
        data = {
            "model": settings.whisper_model or "whisper-large-v3",
            # Per-segment confidence, used to drop text Whisper made up.
            "response_format": "verbose_json",
            "language": "en",
        }
        prompt = self._prompt()
        if prompt:
            data["prompt"] = prompt

        try:
            body = await _post_with_retries(
                url=settings.whisper_api_url
                or "https://api.groq.com/openai/v1/audio/transcriptions",
                files=files,
                data=data,
                headers=headers,
                label="Whisper",
                timeout=WHISPER_TIMEOUT_SECONDS,
            )
        except _TranscriptionFailed as failed:
            self._report_failure(failed.status_code)
            return
        transcript = _confident_text(body or {})

        if transcript and prompt and _echoes_prompt(transcript, prompt):
            logger.info("Ignored transcript that only repeats the STT prompt")
            return

        if transcript:
            yield TranscriptionFrame(
                text=transcript,
                user_id="candidate",
                timestamp=datetime.now(timezone.utc).isoformat(),
                finalized=True,
            )


# ───────────────────────────── Sarvam ─────────────────────────────
# Sarvam's real-time endpoint refuses audio over 30 seconds, and answers can
# run 1-2 minutes, so longer segments are cut at the quietest moment (a pause
# between words) and the pieces are transcribed together.
SARVAM_MAX_CHUNK_SECONDS = 28.0
# Where to look for that pause: the last few seconds before the limit.
SARVAM_SPLIT_SEARCH_SECONDS = 4.0
SARVAM_SPLIT_FRAME_SECONDS = 0.02
# Loudest 20 ms below this (about -50 dBFS) = nobody spoke. Speech is in the thousands.
SARVAM_SILENCE_RMS = 100.0
SARVAM_TIMEOUT_SECONDS = 15.0
# keyterms limits (saaras:v4 only).
SARVAM_MAX_KEYTERMS = 50
SARVAM_MAX_KEYTERM_CHARS = 64

_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9+#./-]*[A-Za-z0-9+#]|[A-Za-z0-9]")


def _keyterms(question: str | None) -> list[str]:
    """Technical words from the question, so Sarvam spells them right
    ("ConcurrentHashMap", "Node.js", "C++", "Kubernetes"). Only the question's
    own words, never the expected answer (Bug 55)."""
    if not question:
        return []
    terms: list[str] = []
    for sentence in re.split(r"(?<=[.?!])\s+", question):
        for index, word in enumerate(_WORD.findall(sentence)):
            technical = (
                any(ch.isupper() for ch in word[1:])  # HashMap, REST, gRPC
                or any(ch.isdigit() for ch in word)  # OAuth2, S3
                or any(ch in "+#./-" for ch in word)  # C++, C#, Node.js
                or (index > 0 and word[0].isupper())  # Kubernetes, Java
            )
            if technical and len(word) <= SARVAM_MAX_KEYTERM_CHARS and word not in terms:
                terms.append(word)
    return terms[:SARVAM_MAX_KEYTERMS]


def _pcm_from_segment(audio: bytes, fallback_rate: int) -> tuple[bytes, int] | None:
    """16-bit mono samples and their rate, or None for any other format."""
    if audio[:4] != b"RIFF":
        return audio, fallback_rate
    try:
        with wave.open(io.BytesIO(audio)) as reader:
            if reader.getnchannels() != 1 or reader.getsampwidth() != 2:
                return None
            return reader.readframes(reader.getnframes()), reader.getframerate()
    except (wave.Error, EOFError):
        return None


def _wav_bytes(pcm: bytes, rate: int) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(rate)
        writer.writeframes(pcm)
    return buffer.getvalue()


def _split_at_pauses(pcm: bytes, rate: int, max_seconds: float = SARVAM_MAX_CHUNK_SECONDS) -> list[bytes]:
    """Pieces of at most max_seconds, each cut at the quietest 20 ms in the
    last few seconds before the limit, so no word is cut in half."""
    bytes_per_second = rate * 2
    max_len = int(max_seconds * bytes_per_second) // 2 * 2
    if len(pcm) <= max_len:
        return [pcm]
    frame_len = max(2, int(SARVAM_SPLIT_FRAME_SECONDS * rate) * 2)
    window = int(SARVAM_SPLIT_SEARCH_SECONDS * bytes_per_second) // frame_len * frame_len
    pieces = []
    start = 0
    while len(pcm) - start > max_len:
        search_from = start + max_len - window
        region = np.frombuffer(pcm[search_from : start + max_len], dtype=np.int16).astype(np.float32)
        frames = region[: len(region) // (frame_len // 2) * (frame_len // 2)].reshape(-1, frame_len // 2)
        quietest = int(np.argmin((frames**2).mean(axis=1))) if len(frames) else 0
        cut = search_from + quietest * frame_len
        if cut <= start:
            cut = start + max_len
        pieces.append(pcm[start:cut])
        start = cut
    pieces.append(pcm[start:])
    return pieces


def _is_silent(pcm: bytes, rate: int) -> bool:
    """True when no 20 ms of the audio is loud enough to be speech."""
    samples = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype=np.int16).astype(np.float32)
    frame = max(1, int(SARVAM_SPLIT_FRAME_SECONDS * rate))
    return all(
        float((samples[i : i + frame] ** 2).mean()) < SARVAM_SILENCE_RMS**2
        for i in range(0, len(samples), frame)
    )


class SarvamSTTService(WhisperHttpSTTService):
    """Transcribe finalized audio segments with Sarvam's speech-to-text.

    Same contract as WhisperHttpSTTService (one TranscriptionFrame per
    answer, failures reported to the interview). Sarvam returns no
    confidence scores, so Whisper's made-up-text filter doesn't apply; the
    interview's own hallucination check (speech_filter) still runs.
    """

    async def _transcribe_piece(self, wav: bytes, keyterms: list[str]) -> str:
        model = settings.sarvam_stt_model or "saaras:v4"
        data = {"model": model, "language_code": settings.sarvam_language_code or "en-IN"}
        if model.startswith("saaras"):
            data["mode"] = "transcribe"
        if keyterms and model.startswith("saaras:v4"):
            data["keyterms"] = json.dumps(keyterms)
        body = await _post_with_retries(
            url=settings.sarvam_stt_url,
            files={"file": ("audio.wav", wav, "audio/wav")},
            data=data,
            headers={"api-subscription-key": settings.sarvam_api_key or ""},
            label="Sarvam",
            timeout=SARVAM_TIMEOUT_SECONDS,
        )
        return str((body or {}).get("transcript") or "").strip()

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame | None, None]:
        if self._too_short(audio):
            return

        rate = self.sample_rate or self._init_sample_rate or 16000
        decoded = _pcm_from_segment(audio, rate)
        if decoded is None:
            pieces = [audio]  # not 16-bit mono: send as is
        else:
            pcm, rate = decoded
            # For silence Sarvam answers with one of the keyterms ("Boot."), a
            # word the candidate never said, so silent pieces are not sent.
            pieces = [
                _wav_bytes(piece, rate)
                for piece in _split_at_pauses(pcm, rate)
                if not _is_silent(piece, rate)
            ]
            if not pieces:
                return
            if len(pieces) > 1:
                logger.info(
                    "Long answer split for Sarvam",
                    extra={"pieces": len(pieces), "seconds": round(len(pcm) / (rate * 2), 1)},
                )

        keyterms = _keyterms(self._prompt())
        results = await asyncio.gather(
            *(self._transcribe_piece(piece, keyterms) for piece in pieces),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, _TranscriptionFailed):
                # Part of the answer is lost: treat it like any failed segment.
                self._report_failure(result.status_code)
                return
            if isinstance(result, BaseException):
                raise result
        transcript = " ".join(part for part in results if part).strip()

        if transcript:
            yield TranscriptionFrame(
                text=transcript,
                user_id="candidate",
                timestamp=datetime.now(timezone.utc).isoformat(),
                finalized=True,
            )


def create_stt_service(**kwargs) -> WhisperHttpSTTService:
    """The STT service STT_PROVIDER asks for ("groq" by default, or "sarvam")."""
    provider = (settings.stt_provider or "groq").strip().lower()
    if provider == "sarvam":
        if settings.sarvam_api_key:
            logger.info("Speech-to-text: Sarvam", extra={"model": settings.sarvam_stt_model})
            return SarvamSTTService(**kwargs)
        logger.error("STT_PROVIDER=sarvam but SARVAM_API_KEY is not set; using Groq Whisper")
    elif provider not in {"groq", "whisper"}:
        logger.error("Unknown STT_PROVIDER; using Groq Whisper", extra={"stt_provider": provider})
    return WhisperHttpSTTService(**kwargs)
