"""A weak answer is scored as given. Screening does not ask a follow-up."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.screening_pipeline.pipecat_policy import PipecatInterviewPolicy

QUESTION = {"id": 1, "question": "HashMap vs ConcurrentHashMap?", "category": "must_have_matched"}


def _policy():
    api_client = MagicMock()
    api_client.update_status = AsyncMock(return_value=True)
    policy = PipecatInterviewPolicy(
        "sess-follow-up",
        evaluator=MagicMock(),
        llm_client=MagicMock(),
        api_client=api_client,
        speech_output=AsyncMock(),
    )
    policy.is_active = True
    policy._ask_next_question = AsyncMock()
    policy._leave_bot_after_close = AsyncMock()
    policy.transcript_log = [
        {
            "interaction_type": "question",
            "question_id": 1,
            "bot_speech": QUESTION["question"],
            "candidate_answer": "",
            "follow_ups": [],
        },
    ]
    return policy


@pytest.mark.asyncio
async def test_a_weak_answer_is_scored_without_asking_a_follow_up():
    policy = _policy()

    with patch(
        "src.screening_pipeline.pipecat_policy.persist_qa_and_evaluation", AsyncMock()
    ) as save_question, patch(
        "src.screening_pipeline.pipecat_policy.persist_interview_close", AsyncMock()
    ) as close:
        await policy._handle_answer(
            QUESTION,
            QUESTION["question"],
            "ConcurrentHashMap uses locking.",
            {"decision": "ASK_FOLLOW_UP", "score": 4, "suggested_follow_up": "Can you elaborate?"},
            None,
        )
        await policy.end_interview("candidate_silence")

    assert len(policy.analysis_evaluations) == 1
    assert policy.analysis_evaluations[0]["score"] == 4
    save_question.assert_awaited_once()
    spoken = [call.args[0] for call in policy.speech_output.await_args_list]
    assert "Can you elaborate?" not in spoken
    assert policy.transcript_log[0]["follow_ups"] == []
    assert close.await_args.args[2] == policy.analysis_evaluations
    policy.api_client.update_status.assert_awaited_once_with("completed")


@pytest.mark.asyncio
async def test_ending_the_interview_does_not_save_the_answer_again():
    policy = _policy()

    with patch(
        "src.screening_pipeline.pipecat_policy.persist_qa_and_evaluation", AsyncMock()
    ) as save_question, patch(
        "src.screening_pipeline.pipecat_policy.persist_interview_close", AsyncMock()
    ):
        await policy._handle_answer(
            QUESTION,
            QUESTION["question"],
            "ConcurrentHashMap uses locking.",
            {"decision": "ASK_FOLLOW_UP", "score": 4, "suggested_follow_up": "Can you elaborate?"},
            None,
        )
        await policy.end_interview("candidate_silence")

    assert len(policy.analysis_evaluations) == 1
    save_question.assert_awaited_once()
