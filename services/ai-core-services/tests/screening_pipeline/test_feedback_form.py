"""Suggestion #154: at the end of the interview the bot posts a link to the
optional candidate feedback form in the meeting chat and says so."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.screening_pipeline.pipecat_policy import PipecatInterviewPolicy
from src.screening_pipeline.prompts import CLOSING_TEXT, CLOSING_WITH_FEEDBACK_TEXT

LINK = "http://localhost:5173/feedback/abc-1-sig"


def _policy(*, link=LINK, answered=True, bot_id="bot-1"):
    api_client = MagicMock()
    api_client.get_feedback_link = AsyncMock(return_value=link)
    policy = PipecatInterviewPolicy(
        "sess-1",
        evaluator=MagicMock(),
        llm_client=MagicMock(),
        api_client=api_client,
        speech_output=AsyncMock(),
    )
    policy.session = MagicMock(interview_metadata={"bot_id": bot_id} if bot_id else {})
    if answered:
        policy.transcript_log.append(
            {"interaction_type": "question", "bot_speech": "Q1", "candidate_answer": "An answer"}
        )
    return policy


@pytest.mark.asyncio
async def test_link_is_posted_in_the_chat_and_the_closing_mentions_it():
    policy = _policy()
    with patch(
        "src.screening_pipeline.pipecat_policy.bot_client.send_chat_message",
        AsyncMock(return_value=True),
    ) as send:
        text = await policy._closing_text()

    assert text == CLOSING_WITH_FEEDBACK_TEXT
    bot_id, message = send.await_args.args
    assert bot_id == "bot-1" and LINK in message


@pytest.mark.asyncio
async def test_the_link_is_posted_only_once():
    policy = _policy()
    with patch(
        "src.screening_pipeline.pipecat_policy.bot_client.send_chat_message",
        AsyncMock(return_value=True),
    ) as send:
        await policy._closing_text()
        await policy._closing_text()

    send.assert_awaited_once()


@pytest.mark.asyncio
async def test_plain_closing_when_the_chat_message_fails():
    policy = _policy()
    with patch(
        "src.screening_pipeline.pipecat_policy.bot_client.send_chat_message",
        AsyncMock(return_value=False),
    ):
        assert await policy._closing_text() == CLOSING_TEXT


@pytest.mark.asyncio
async def test_plain_closing_without_a_link():
    policy = _policy(link=None)
    with patch(
        "src.screening_pipeline.pipecat_policy.bot_client.send_chat_message", AsyncMock()
    ) as send:
        assert await policy._closing_text() == CLOSING_TEXT
    send.assert_not_awaited()


@pytest.mark.asyncio
async def test_no_form_for_a_candidate_who_never_answered():
    policy = _policy(answered=False)
    with patch(
        "src.screening_pipeline.pipecat_policy.bot_client.send_chat_message", AsyncMock()
    ) as send:
        assert await policy._closing_text() == CLOSING_TEXT
    send.assert_not_awaited()
    policy.api_client.get_feedback_link.assert_not_awaited()


@pytest.mark.asyncio
async def test_no_form_when_turned_off(monkeypatch):
    monkeypatch.setattr(
        "src.screening_pipeline.pipecat_policy.settings.screening_feedback_form_enabled", False
    )
    policy = _policy()
    with patch(
        "src.screening_pipeline.pipecat_policy.bot_client.send_chat_message", AsyncMock()
    ) as send:
        assert await policy._closing_text() == CLOSING_TEXT
    send.assert_not_awaited()


@pytest.mark.asyncio
async def test_closing_transcript_records_what_was_said():
    policy = _policy()
    with patch(
        "src.screening_pipeline.pipecat_policy.bot_client.send_chat_message",
        AsyncMock(return_value=True),
    ), patch.object(policy, "speak", AsyncMock()) as speak:
        await policy._close_interview()
        policy._closing_reply_timeout_task.cancel()

    speak.assert_awaited_once_with(CLOSING_WITH_FEEDBACK_TEXT)
    assert policy.transcript_log[-1]["bot_speech"] == CLOSING_WITH_FEEDBACK_TEXT
