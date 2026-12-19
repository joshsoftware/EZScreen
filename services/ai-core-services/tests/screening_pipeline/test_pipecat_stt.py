from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.screening_pipeline.pipecat_policy import PipecatInterviewPolicy
from src.screening_pipeline.pipecat_stt import WhisperHttpSTTService, _echoes_prompt

QUESTION = {
    "question": "Can you explain the difference between a HashMap and a ConcurrentHashMap?",
    "skill_focus": "Core Java",
    "expected_keywords": ["thread-safety", "CAS"],
}


def _policy():
    return PipecatInterviewPolicy(
        "session-id", evaluator=MagicMock(), api_client=MagicMock(), speech_output=AsyncMock()
    )


def test_stt_prompt_is_the_question_without_answer_keywords():
    policy = _policy()
    assert policy.stt_prompt() is None  # greeting: no question yet

    policy.current_question_obj = QUESTION

    assert policy.stt_prompt() == (
        "Can you explain the difference between a HashMap and a ConcurrentHashMap?"
    )


def test_echoed_prompt_is_detected_but_real_answers_are_not():
    prompt = "Can you explain the difference between a HashMap and a ConcurrentHashMap?"
    assert _echoes_prompt("the difference between a HashMap and a ConcurrentHashMap", prompt)
    assert not _echoes_prompt("A HashMap allows one null key", prompt)
    assert not _echoes_prompt("HashMap", prompt)  # too short to judge


def _whisper_response(text):
    response = MagicMock()
    response.raise_for_status = MagicMock()
    response.json.return_value = {"text": text}
    client = MagicMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    client.post = AsyncMock(return_value=response)
    return client


@pytest.mark.asyncio
async def test_whisper_request_includes_the_prompt_and_drops_echoes():
    service = WhisperHttpSTTService(
        sample_rate=16000, prompt_provider=lambda: QUESTION["question"]
    )
    audio = bytes(16000 * 2)

    client = _whisper_response("A ConcurrentHashMap is thread safe.")
    with patch("src.screening_pipeline.pipecat_stt.httpx.AsyncClient", return_value=client):
        frames = [frame async for frame in service.run_stt(audio)]
    assert client.post.await_args.kwargs["data"]["prompt"] == QUESTION["question"]
    assert frames[0].text == "A ConcurrentHashMap is thread safe."

    echo = _whisper_response("explain the difference between a HashMap and a ConcurrentHashMap")
    with patch("src.screening_pipeline.pipecat_stt.httpx.AsyncClient", return_value=echo):
        assert [frame async for frame in service.run_stt(audio)] == []


def test_low_confidence_segments_are_dropped():
    from src.screening_pipeline.pipecat_stt import _confident_text

    body = {
        "text": "A HashMap is not thread safe. See you on the next slide.",
        "segments": [
            {"text": " A HashMap is not thread safe.", "no_speech_prob": 0.01, "avg_logprob": -0.25, "compression_ratio": 1.1},
            {"text": " See you on the next slide.", "no_speech_prob": 0.85, "avg_logprob": -0.8, "compression_ratio": 1.0},
            {"text": " slide slide slide slide", "no_speech_prob": 0.1, "avg_logprob": -0.3, "compression_ratio": 3.1},
            {"text": " mumble", "no_speech_prob": 0.2, "avg_logprob": -1.4, "compression_ratio": 1.0},
        ],
    }

    assert _confident_text(body) == "A HashMap is not thread safe."
    assert _confident_text({"text": " plain json "}) == "plain json"


def test_long_hard_to_transcribe_answer_is_kept():
    """A real 17-second answer on a noisy mic came back below the log-prob
    bar and was dropped whole; the bot then asked "Are you there?"."""
    from src.screening_pipeline.pipecat_stt import _confident_text

    answer = " I'll choose a ConcurrentHashMap when I want the maps to be synchronized."
    body = {
        "text": answer,
        "segments": [
            {"text": answer, "no_speech_prob": 0.04, "avg_logprob": -1.1, "compression_ratio": 1.5},
        ],
    }

    assert _confident_text(body) == answer.strip()


@pytest.mark.asyncio
async def test_whisper_timeout_is_retried_once():
    import httpx

    service = WhisperHttpSTTService(sample_rate=16000)
    ok = _whisper_response("A ConcurrentHashMap is thread safe.")
    failing = MagicMock()
    failing.__aenter__ = AsyncMock(return_value=failing)
    failing.__aexit__ = AsyncMock(return_value=False)
    failing.post = AsyncMock(side_effect=httpx.ReadTimeout(""))
    with patch(
        "src.screening_pipeline.pipecat_stt.httpx.AsyncClient", side_effect=[failing, ok]
    ):
        frames = [frame async for frame in service.run_stt(bytes(16000 * 2))]

    assert [f.text for f in frames] == ["A ConcurrentHashMap is thread safe."]


@pytest.mark.asyncio
async def test_rate_limited_transcription_is_retried_not_dropped():
    """A 429 from the STT provider used to drop the candidate's answer."""
    import httpx

    service = WhisperHttpSTTService(sample_rate=16000)
    audio = bytes(16000 * 2)

    limited = httpx.Response(
        429, headers={"retry-after": "30"}, request=httpx.Request("POST", "https://stt")
    )
    rate_limited = MagicMock()
    rate_limited.raise_for_status = MagicMock(
        side_effect=httpx.HTTPStatusError("429", request=limited.request, response=limited)
    )
    ok = MagicMock()
    ok.raise_for_status = MagicMock()
    ok.json.return_value = {"text": "A HashMap is not thread safe."}
    client = MagicMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    client.post = AsyncMock(side_effect=[rate_limited, ok])

    with patch("src.screening_pipeline.pipecat_stt.httpx.AsyncClient", return_value=client), patch(
        "src.screening_pipeline.pipecat_stt.asyncio.sleep", AsyncMock()
    ) as wait:
        frames = [frame async for frame in service.run_stt(audio)]

    assert [frame.text for frame in frames] == ["A HashMap is not thread safe."]
    # Retry-After is honoured but capped for a live conversation.
    wait.assert_awaited_once_with(2.0)


# ───────────────────────────── Sarvam ─────────────────────────────

def _tone(seconds, rate=16000, amplitude=8000):
    import numpy as np

    t = np.arange(int(seconds * rate)) / rate
    return (amplitude * np.sin(2 * np.pi * 220 * t)).astype(np.int16).tobytes()


def _silence(seconds, rate=16000):
    return bytes(int(seconds * rate) * 2)


def _sarvam_client(*transcripts, status=200):
    import httpx

    responses = []
    for text in transcripts:
        response = MagicMock()
        if status >= 400:
            request = httpx.Request("POST", "https://api.sarvam.ai/speech-to-text")
            error = httpx.HTTPStatusError(
                "error", request=request, response=httpx.Response(status, request=request)
            )
            response.raise_for_status = MagicMock(side_effect=error)
        else:
            response.raise_for_status = MagicMock()
        response.json.return_value = {"request_id": "r", "transcript": text}
        responses.append(response)
    client = MagicMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    client.post = AsyncMock(side_effect=responses)
    return client


def test_keyterms_are_the_questions_technical_words():
    from src.screening_pipeline.pipecat_stt import _keyterms

    assert _keyterms(QUESTION["question"]) == ["HashMap", "ConcurrentHashMap"]
    assert _keyterms("How do you deploy a Node.js app to Kubernetes with C++ and S3?") == [
        "Node.js", "Kubernetes", "C++", "S3",
    ]
    assert _keyterms("Tell me about yourself.") == []
    assert _keyterms(None) == []


def test_long_answers_are_split_at_a_pause_under_30_seconds():
    from src.screening_pipeline.pipecat_stt import _split_at_pauses

    rate = 16000
    # 26 s speech, 1 s pause, 30 s speech, 1 s pause, 10 s speech = 68 s.
    pcm = _tone(26) + _silence(1) + _tone(30) + _silence(1) + _tone(10)
    pieces = _split_at_pauses(pcm, rate)

    assert b"".join(pieces) == pcm  # nothing lost or repeated
    assert all(len(p) <= 28 * rate * 2 for p in pieces)
    # The first cut falls inside the first pause (26-27 s), not mid-word.
    assert 26 * rate * 2 <= len(pieces[0]) <= 27 * rate * 2
    assert _split_at_pauses(_tone(20), rate) == [_tone(20)]


@pytest.mark.asyncio
async def test_sarvam_request_and_long_answer_is_joined():
    from src.screening_pipeline.pipecat_stt import SarvamSTTService, _wav_bytes

    service = SarvamSTTService(sample_rate=16000, prompt_provider=lambda: QUESTION["question"])
    audio = _wav_bytes(_tone(26) + _silence(1) + _tone(20), 16000)  # 47 s: two pieces

    client = _sarvam_client("A HashMap is not thread safe,", "a ConcurrentHashMap is.")
    with patch("src.screening_pipeline.pipecat_stt.settings.sarvam_api_key", "test-key"), patch(
        "src.screening_pipeline.pipecat_stt.httpx.AsyncClient", return_value=client
    ):
        frames = [frame async for frame in service.run_stt(audio)]

    assert [f.text for f in frames] == ["A HashMap is not thread safe, a ConcurrentHashMap is."]
    assert client.post.await_count == 2
    kwargs = client.post.await_args.kwargs
    assert kwargs["headers"] == {"api-subscription-key": "test-key"}
    assert kwargs["data"]["model"] == "saaras:v4"
    assert kwargs["data"]["mode"] == "transcribe"
    assert kwargs["data"]["language_code"] == "en-IN"
    assert kwargs["data"]["keyterms"] == '["HashMap", "ConcurrentHashMap"]'


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "pcm, requests",
    [
        (_tone(26.5) + _silence(1.8), 1),  # split leaves a silent tail
        (_silence(3), 0),  # nobody spoke at all
        (_tone(3, amplitude=400), 1),  # a quiet speaker is still sent
    ],
)
async def test_silent_audio_is_not_sent_to_sarvam(pcm, requests):
    """Sarvam returns a keyterm ("Boot.") for silence."""
    from src.screening_pipeline.pipecat_stt import SarvamSTTService, _wav_bytes

    service = SarvamSTTService(sample_rate=16000, prompt_provider=lambda: QUESTION["question"])
    client = _sarvam_client("The answer.", "Boot.")
    with patch("src.screening_pipeline.pipecat_stt.httpx.AsyncClient", return_value=client):
        frames = [frame async for frame in service.run_stt(_wav_bytes(pcm, 16000))]

    assert client.post.await_count == requests
    assert [f.text for f in frames] == ["The answer."] * requests


@pytest.mark.asyncio
async def test_sarvam_out_of_credits_is_reported_not_retried():
    """402 = Sarvam credits used up: retrying can't help, and the interview
    must know the answer was lost (not that the candidate went silent)."""
    from src.screening_pipeline.pipecat_stt import SarvamSTTService, _wav_bytes

    failures = []
    service = SarvamSTTService(sample_rate=16000, failure_listener=failures.append)
    client = _sarvam_client("unused", status=402)
    with patch("src.screening_pipeline.pipecat_stt.httpx.AsyncClient", return_value=client):
        frames = [frame async for frame in service.run_stt(_wav_bytes(_tone(5), 16000))]

    assert frames == []
    assert client.post.await_count == 1
    assert failures == [402]


def test_stt_provider_setting_picks_the_service():
    from src.screening_pipeline.pipecat_stt import SarvamSTTService, create_stt_service

    target = "src.screening_pipeline.pipecat_stt.settings"
    with patch(f"{target}.stt_provider", "groq"):
        assert type(create_stt_service(sample_rate=16000)) is WhisperHttpSTTService
    with patch(f"{target}.stt_provider", "sarvam"), patch(f"{target}.sarvam_api_key", "k"):
        assert type(create_stt_service(sample_rate=16000)) is SarvamSTTService
    # Sarvam chosen but no key: fall back to Groq instead of breaking interviews.
    with patch(f"{target}.stt_provider", "sarvam"), patch(f"{target}.sarvam_api_key", None):
        assert type(create_stt_service(sample_rate=16000)) is WhisperHttpSTTService
