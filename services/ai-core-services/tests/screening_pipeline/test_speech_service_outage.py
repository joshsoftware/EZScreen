"""The STT provider stops transcribing (e.g. Groq's daily quota): the
interview must not blame the candidate for "silence" it couldn't hear."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.screening_pipeline.persistence import build_final_summary, no_scored_answers_summary
from src.screening_pipeline.pipecat_policy import PipecatInterviewPolicy

M = "must_have_matched"


def _policy(*, answered: bool):
    api_client = MagicMock()
    api_client.update_status = AsyncMock(return_value=True)
    policy = PipecatInterviewPolicy(
        "sess-stt-outage",
        evaluator=MagicMock(),
        llm_client=MagicMock(),
        api_client=api_client,
        speech_output=AsyncMock(),
    )
    policy.is_active = True
    policy._leave_bot_after_close = AsyncMock()
    policy._candidate_responded = lambda: answered
    return policy


async def _end(policy, reason):
    with patch(
        "src.screening_pipeline.pipecat_policy.persist_interview_close", AsyncMock()
    ) as close:
        await policy.end_interview(reason)
    return close


@pytest.mark.asyncio
async def test_silence_after_failed_transcriptions_is_reported_as_a_speech_service_outage():
    policy = _policy(answered=True)
    policy.note_stt_failure(429)
    policy.note_stt_failure(429)

    close = await _end(policy, "candidate_silence")

    assert policy.termination_reason == "speech_service_unavailable"
    assert close.await_args.kwargs["termination_reason"] == "speech_service_unavailable"
    policy.api_client.update_status.assert_awaited_once_with("completed")


@pytest.mark.asyncio
async def test_no_answer_heard_because_of_the_outage_is_not_called_absent():
    policy = _policy(answered=False)
    policy.note_stt_failure(429)

    await _end(policy, "candidate_silence")

    assert policy.termination_reason == "speech_service_unavailable"
    # Still a no-show for status (nothing was answered), which HR can reschedule.
    policy.api_client.update_status.assert_awaited_once_with("no_show")


@pytest.mark.asyncio
async def test_real_silence_is_still_silence():
    policy = _policy(answered=True)

    await _end(policy, "candidate_silence")

    assert policy.termination_reason == "candidate_silence"


@pytest.mark.asyncio
async def test_a_failure_followed_by_heard_speech_does_not_count():
    policy = _policy(answered=True)
    policy.note_stt_failure(429)
    policy._stt_failures_since_heard = 0  # what speech-received does

    await _end(policy, "candidate_silence")

    assert policy.termination_reason == "candidate_silence"


@pytest.mark.asyncio
async def test_hr_summary_says_it_was_our_problem_and_to_reschedule():
    llm = MagicMock()
    llm.openai_chat_generate = AsyncMock(side_effect=RuntimeError("no AI summary"))

    few = [{"category": M, "score": 7, "follow_ups": []} for _ in range(3)]
    summary = await build_final_summary(llm, few, termination_reason="speech_service_unavailable")
    first = summary["final_recommendation"].splitlines()[0]
    assert first.startswith("• Incomplete: only 3 question(s) were answered before our speech")
    assert "not the candidate's; reschedule the screening." in first
    assert "Consider rescheduling" not in first
    assert summary["termination_reason"] == "speech_service_unavailable"

    enough = [{"category": M, "score": 7, "follow_ups": []} for _ in range(5)]
    summary = await build_final_summary(llm, enough, termination_reason="speech_service_unavailable")
    assert summary["final_recommendation"].splitlines()[0].startswith(
        "• Ended early: our speech recognition service stopped working"
    )

    none = no_scored_answers_summary("speech_service_unavailable")
    assert "candidate was not at fault" in none["final_recommendation"]
