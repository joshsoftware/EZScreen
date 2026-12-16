"""The bot waits in the meeting for the candidate before greeting.

A candidate who joined a few minutes late found the bot gone: it greeted an
empty meeting, asked the first question and left after ~2 minutes of silence.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.screening_pipeline.candidate_presence import (
    forget_session,
    is_candidate_present,
    mark_candidate_joined,
)
from src.screening_pipeline.pipecat_policy import PipecatInterviewPolicy
from src.screening_pipeline.prompts import GREETING_TEXT
from src.screening_pipeline.webhook_handler import process_participant_event


def _policy(session_id="sess-join"):
    api_client = MagicMock()
    api_client.update_status = AsyncMock(return_value=True)
    policy = PipecatInterviewPolicy(
        session_id,
        evaluator=MagicMock(),
        llm_client=MagicMock(),
        api_client=api_client,
        speech_output=AsyncMock(),
    )
    policy._leave_bot_after_close = AsyncMock()
    return policy


async def _start(policy):
    session = MagicMock(id=policy.session_id, status="in_progress", generated_questions=[])
    with patch(
        "src.screening_pipeline.pipecat_policy.interview_session_repo.get_by_id",
        AsyncMock(return_value=session),
    ):
        await policy.start()


def _spoken(policy):
    return [call.args[0] for call in policy.speech_output.await_args_list]


@pytest.fixture(autouse=True)
def _clean_presence():
    forget_session("sess-join")
    yield
    forget_session("sess-join")


@pytest.mark.asyncio
async def test_bot_waits_silently_until_the_candidate_joins():
    policy = _policy()
    await _start(policy)

    assert policy.current_interaction_state == "waiting_for_candidate"
    assert _spoken(policy) == []

    await policy.candidate_joined()

    assert _spoken(policy) == [GREETING_TEXT]
    assert policy.current_interaction_state == "listening"
    await policy.end_interview("test")


@pytest.mark.asyncio
async def test_candidate_already_in_the_meeting_is_greeted_at_once():
    """Attendee reports people already in the call as the bot joins,
    possibly before the runtime exists."""
    mark_candidate_joined("sess-join")
    policy = _policy()
    await _start(policy)

    assert _spoken(policy) == [GREETING_TEXT]
    await policy.end_interview("test")


@pytest.mark.asyncio
async def test_speech_while_waiting_starts_the_interview():
    """Fallback in case the join webhook is missed."""
    policy = _policy()
    await _start(policy)

    policy.handle_candidate_activity()
    await asyncio.sleep(0)
    await asyncio.sleep(0)

    assert _spoken(policy) == [GREETING_TEXT]
    await policy.end_interview("test")


@pytest.mark.asyncio
async def test_nobody_joins_within_the_wait_is_a_no_show(monkeypatch):
    monkeypatch.setattr("src.screening_pipeline.pipecat_policy.CANDIDATE_JOIN_WAIT_SECONDS", 0)
    policy = _policy()
    with patch("src.screening_pipeline.pipecat_policy.persist_interview_close", AsyncMock()):
        await _start(policy)
        await policy._candidate_wait_task

    assert _spoken(policy) == []
    assert policy.termination_reason == "candidate_absent"
    policy.api_client.update_status.assert_awaited_once_with("no_show")
    policy._leave_bot_after_close.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_rescheduled_attempt_does_not_inherit_presence():
    """The session row is reused after a reschedule; the earlier attempt's
    join must not make the next bot greet an empty meeting."""
    mark_candidate_joined("sess-join")
    policy = _policy()
    with patch("src.screening_pipeline.pipecat_policy.persist_interview_close", AsyncMock()):
        await _start(policy)
        await policy.end_interview("questions_completed")

    assert not is_candidate_present("sess-join")


@pytest.mark.asyncio
async def test_join_webhook_starts_a_waiting_interview():
    policy = _policy()
    await _start(policy)
    runtime = MagicMock()
    runtime.policy = policy
    session = MagicMock(id="sess-join")

    with patch(
        "src.screening_pipeline.webhook_handler.interview_session_repo.get_by_bot_id",
        AsyncMock(return_value=session),
    ), patch("src.screening_pipeline.audio_websocket.active_sessions", {"sess-join": runtime}):
        await process_participant_event(
            {"bot_id": "bot-1", "data": {"event_type": "join", "participant_uuid": "p-1"}}
        )

    assert _spoken(policy) == [GREETING_TEXT]
    await policy.end_interview("test")


def test_pipeline_outlives_the_silent_wait_for_a_late_candidate():
    """Pipecat's default 5-minute idle timeout cancelled the pipeline while
    the bot waited silently: a no-show after 5 minutes, and a dead bot left
    sitting in the meeting."""
    from src.screening_pipeline.pipecat_runtime import PipecatInterviewRuntime
    from src.screening_pipeline.prompts import CANDIDATE_JOIN_WAIT_SECONDS

    runtime = PipecatInterviewRuntime(MagicMock(), "sess-join")

    assert runtime.task._idle_timeout_secs > CANDIDATE_JOIN_WAIT_SECONDS


@pytest.mark.asyncio
async def test_runtime_teardown_takes_the_bot_out_of_the_meeting():
    policy = _policy()
    await _start(policy)

    with patch("src.screening_pipeline.pipecat_policy.persist_interview_close", AsyncMock()):
        await policy.cleanup()

    policy._leave_bot_after_close.assert_awaited_once()


# ── Note-takers and late candidates (12:00 interview, Dec 16) ──
# Fireflies.ai joined at 12:00:04, the bot took it for the candidate and
# started in an empty meeting; the candidate joined at 12:01:53 and the bot
# ended as absent at 12:02:59.


@pytest.mark.parametrize(
    "name, expected",
    [
        ("Fireflies.ai", True),
        ("Fireflies.ai Notetaker Priya", True),
        ("read.ai", True),
        ("Read.ai meeting notes", True),
        ("Otter.ai", True),
        ("Fathom Notetaker", True),
        ("tl;dv Recorder", True),
        ("Rushikesh", False),
        ("Ann Abbott", False),
        ("", False),
        (None, False),
    ],
)
def test_note_taker_names(name, expected):
    from src.screening_pipeline.candidate_presence import is_notetaker

    assert is_notetaker(name) is expected


async def _join(policy, name):
    runtime = MagicMock()
    runtime.policy = policy
    with patch(
        "src.screening_pipeline.webhook_handler.interview_session_repo.get_by_bot_id",
        AsyncMock(return_value=MagicMock(id=policy.session_id)),
    ), patch("src.screening_pipeline.audio_websocket.active_sessions", {policy.session_id: runtime}):
        await process_participant_event(
            {"bot_id": "bot-1", "data": {"event_type": "join", "participant_name": name}}
        )


@pytest.mark.asyncio
async def test_note_taker_join_does_not_start_the_interview():
    policy = _policy()
    await _start(policy)

    await _join(policy, "Fireflies.ai")

    assert policy.current_interaction_state == "waiting_for_candidate"
    assert _spoken(policy) == []
    assert not is_candidate_present("sess-join")

    await _join(policy, "Rushikesh")

    assert _spoken(policy) == [GREETING_TEXT]
    await policy.end_interview("test")


async def _started_for_someone_else(policy, seconds_ago=30):
    """The bot greeted someone else (already there) and nobody answered."""
    mark_candidate_joined("sess-join")
    await _start(policy)
    assert _spoken(policy) == [GREETING_TEXT]
    policy._interview_started_at = asyncio.get_running_loop().time() - seconds_ago
    policy.speech_output.reset_mock()


@pytest.mark.asyncio
async def test_late_candidate_hears_the_greeting_again_with_full_reply_time():
    policy = _policy()
    await _started_for_someone_else(policy)
    policy._greeting_ready_prompted = True
    policy._silence_prompt_count = 2

    await policy.candidate_joined()

    assert _spoken(policy) == [GREETING_TEXT]
    assert policy.current_interaction_state == "listening"
    assert policy._greeting_ready_prompted is False
    assert policy._silence_prompt_count == 0

    # Only once: a second late join (an observer) doesn't restart again.
    await policy.candidate_joined()
    assert _spoken(policy) == [GREETING_TEXT]
    await policy.end_interview("test")


@pytest.mark.asyncio
async def test_late_candidate_hears_the_current_question_again():
    from src.screening_pipeline.prompts import REPEAT_QUESTION_PREFIX_TEXT

    policy = _policy()
    await _started_for_someone_else(policy)
    policy.transcript_log.append(
        {"interaction_type": "question", "bot_speech": "What is a goroutine?", "candidate_answer": ""}
    )
    policy._silence_prompt_count = 2

    await policy.candidate_joined()

    assert _spoken(policy) == [REPEAT_QUESTION_PREFIX_TEXT, "What is a goroutine?"]
    assert policy._silence_prompt_count == 0
    assert policy.current_interaction_state == "listening"
    await policy.end_interview("test")


@pytest.mark.asyncio
async def test_join_reported_as_the_bot_starts_does_not_restart():
    """People already in the call are reported right as the bot joins."""
    policy = _policy()
    await _started_for_someone_else(policy, seconds_ago=2)

    await policy.candidate_joined()

    assert _spoken(policy) == []
    await policy.end_interview("test")


@pytest.mark.asyncio
async def test_join_after_the_candidate_answered_does_not_restart():
    policy = _policy()
    await _started_for_someone_else(policy)
    policy.transcript_log[-1]["candidate_answer"] = "Hi, I am Rushikesh."

    await policy.candidate_joined()

    assert _spoken(policy) == []
    await policy.end_interview("test")


@pytest.mark.asyncio
async def test_observer_joining_during_the_greeting_does_not_restart_it():
    """Dec 16, 14:01: someone joined 34s into the greeting, before the
    candidate could reply, and the bot said the whole greeting again."""
    policy = _policy()
    await _started_for_someone_else(policy, seconds_ago=34)
    assert policy._greeting_ready_prompted is False
    assert policy._silence_prompt_count == 0

    await policy.candidate_joined()

    assert _spoken(policy) == []
    await policy.end_interview("test")


@pytest.mark.asyncio
async def test_restart_reschedules_the_pre_warm_of_upcoming_screenings():
    """The pre-warm lived only in memory from dispatch: after a restart the
    14:00 greeting was synthesized live while the candidate waited ~1 min."""
    from src.meeting_bot import client as bot_client
    from src.meeting_bot.schemas import InterviewSessionDetailResponse

    upcoming = [
        InterviewSessionDetailResponse(
            id="sess-15", application_id="app-15", status="scheduled",
            scheduled_at="2026-12-16T09:30:00+00:00",
            generated_questions=[{"id": 1, "question": "What is a goroutine?"}],
        ),
    ]
    schedule = MagicMock()
    with patch.object(bot_client.interview_session_repo, "list_upcoming", AsyncMock(return_value=upcoming)), \
         patch.object(bot_client.interview_session_repo, "get_interview_intro", AsyncMock(return_value=None)), \
         patch.object(bot_client.tts_prewarm_registry, "schedule", schedule):
        assert await bot_client.rewarm_upcoming_sessions() == 1

    session_id, questions = schedule.call_args.args
    assert session_id == "sess-15"
    assert questions[0]["question"] == "What is a goroutine?"
    assert schedule.call_args.kwargs["join_at"].isoformat() == "2026-12-16T09:30:00+00:00"


@pytest.mark.asyncio
async def test_pre_warm_reschedule_never_breaks_startup():
    from src.meeting_bot import client as bot_client

    with patch.object(bot_client.interview_session_repo, "list_upcoming", AsyncMock(side_effect=RuntimeError("db down"))):
        assert await bot_client.rewarm_upcoming_sessions() == 0
