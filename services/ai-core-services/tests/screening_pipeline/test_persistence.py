from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.screening_pipeline.persistence import (
    build_completed_question_payload,
    persist_interview_close,
    persist_qa_and_evaluation,
)


def test_build_completed_question_payload_builds_qa_entry_and_evaluation():
    with patch(
        "src.screening_pipeline.persistence.AnswerEvaluator.build_qa_entry",
        return_value={"question_id": 1},
    ), patch(
        "src.screening_pipeline.persistence.AnswerEvaluator.build_evaluation_block",
        return_value={"question_id": 1, "score": 8},
    ):
        qa_entry, evaluation = build_completed_question_payload(
            question_obj={"id": 1},
            current_q="What is Docker?",
            transcript="Containers",
            primary_eval={"score": 8},
            current_eval={"score": 8},
            question_number=1,
            follow_ups=None,
        )

    assert qa_entry == {"question_id": 1}
    assert evaluation["score"] == 8


@pytest.mark.asyncio
async def test_persist_qa_and_evaluation_saves_transcript_then_evaluation():
    api_client = MagicMock()
    api_client.save_transcript = AsyncMock()
    api_client.save_evaluation = AsyncMock()

    await persist_qa_and_evaluation(
        api_client, {"question_id": 1}, {"question_id": 1, "score": 8}
    )

    api_client.save_transcript.assert_awaited_once_with({"question_id": 1})
    api_client.save_evaluation.assert_awaited_once_with({"question_id": 1, "score": 8})


@pytest.mark.asyncio
async def test_persist_qa_and_evaluation_does_not_raise_when_core_api_rejects():
    api_client = MagicMock()
    api_client.save_transcript = AsyncMock(return_value=True)
    api_client.save_evaluation = AsyncMock(return_value=False)

    # SessionApiClient already logs/handles HTTP failures internally and
    # returns False rather than raising; a background persist task must not
    # raise either, since nothing awaits its result inline.
    await persist_qa_and_evaluation(
        api_client, {"question_id": 1}, {"question_id": 1, "score": 8}
    )


@pytest.mark.asyncio
async def test_persist_interview_close_calls_summary_and_metadata():
    api_client = MagicMock()
    api_client.save_final_summary = AsyncMock()
    api_client.save_interview_metadata = AsyncMock()

    llm_client = MagicMock()
    llm_client.openai_chat_generate = AsyncMock(return_value=MagicMock(response='{"interview_summary": ["point 1"]}'))
    await persist_interview_close(api_client, llm_client, [{"score": 7, "category": "must_have_matched"}], [{"bot_speech": "hi"}])

    summary = api_client.save_final_summary.await_args.args[0]
    # Only Must-have was scored, so Domain, Good to have, and Skill gaps
    # add their weights to it: 7/10 × 100 = 70, overall 7.0.
    assert summary["overall_score"] == 7.0
    assert summary["raw_must_have_score"] == 70.0
    assert summary["total_score"] == 70.0
    assert summary["max_possible_score"] == 100.0
    prompt = llm_client.openai_chat_generate.await_args.kwargs["prompt"]
    assert "Must-have 60, Domain 20, Good to have 10, Skill gaps 10" in prompt
    assert "7.0 / 10" in prompt
    api_client.save_interview_metadata.assert_awaited_once()


@pytest.mark.asyncio
async def test_interview_with_no_scored_answer_still_gets_a_final_result():
    """Bug-038: no summary meant "Analysis is not available yet" forever."""
    api_client = MagicMock()
    api_client.save_final_summary = AsyncMock()
    api_client.save_interview_metadata = AsyncMock()

    await persist_interview_close(
        api_client, MagicMock(), [], [{"bot_speech": "hi"}], termination_reason="candidate_silence"
    )

    summary = api_client.save_final_summary.await_args.args[0]
    assert summary["overall_score"] == 0.0 and summary["max_possible_score"] == 100.0
    assert "stopped responding" in summary["final_recommendation"]
    api_client.save_interview_metadata.assert_awaited_once()


@pytest.mark.parametrize("reason", ["tts_unavailable", "pipeline_failed"])
@pytest.mark.asyncio
async def test_our_own_failure_is_not_recorded_as_the_candidates_result(reason):
    api_client = MagicMock()
    api_client.save_final_summary = AsyncMock()
    api_client.save_interview_metadata = AsyncMock()

    await persist_interview_close(api_client, MagicMock(), [], [{"bot_speech": "hi"}], termination_reason=reason)

    api_client.save_final_summary.assert_not_awaited()
    api_client.save_interview_metadata.assert_awaited_once()

def _close_clients(summary_points=("point 1",)):
    api_client = MagicMock()
    api_client.save_final_summary = AsyncMock()
    api_client.save_interview_metadata = AsyncMock()
    llm_client = MagicMock()
    llm_client.openai_chat_generate = AsyncMock(
        return_value=MagicMock(response='{"interview_summary": %s}' % list(summary_points).__repr__().replace("'", '"'))
    )
    return api_client, llm_client


@pytest.mark.asyncio
async def test_one_answer_before_a_disconnect_is_marked_incomplete_with_the_reason():
    api_client, llm_client = _close_clients()
    await persist_interview_close(
        api_client,
        llm_client,
        [{"score": 7, "category": "must_have_matched"}],
        [],
        termination_reason="transport_disconnected",
    )

    summary = api_client.save_final_summary.await_args.args[0]
    assert summary["termination_reason"] == "transport_disconnected"
    first_line = summary["final_recommendation"].splitlines()[0]
    assert first_line.startswith("• Incomplete: only 1 question(s) were answered")
    assert "the bot lost its connection to the meeting" in first_line
    prompt = llm_client.openai_chat_generate.await_args.kwargs["prompt"]
    assert "too few to judge" in prompt


@pytest.mark.asyncio
async def test_enough_answers_are_not_marked_incomplete():
    api_client, llm_client = _close_clients()
    evaluations = [{"score": 7, "category": "must_have_matched"}] * 4
    await persist_interview_close(
        api_client, llm_client, evaluations, [], termination_reason="candidate_left"
    )

    summary = api_client.save_final_summary.await_args.args[0]
    assert summary["termination_reason"] == "candidate_left"
    assert "Incomplete" not in summary["final_recommendation"]


@pytest.mark.asyncio
async def test_no_scored_answers_summary_keeps_the_reason():
    api_client, _ = _close_clients()
    await persist_interview_close(
        api_client, MagicMock(), [], [], termination_reason="candidate_absent"
    )

    assert api_client.save_final_summary.await_args.args[0]["termination_reason"] == "candidate_absent"
