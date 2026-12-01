from unittest.mock import AsyncMock, MagicMock

import pytest

from src.parsing.schemas import ParsedJDData
from src.question_generation.generator import QuestionGenerator
from src.question_generation.schemas import GenerateQuestionsRequest, GeneratedQuestion


def _question(text: str, depth: str) -> dict:
    return {
        "id": 1,
        "category": "must_have_matched",
        "skill_focus": "Python",
        "question": text,
        "expected_keywords": ["event loop"],
        "answer_depth": depth,
    }


@pytest.mark.asyncio
async def test_question_generator_always_builds_both_sets():
    llm = MagicMock()

    async def respond(prompt, **kwargs):
        if "under one minute" in prompt:
            return MagicMock(response=[_question("Which statement is true?", "aware")])
        return MagicMock(response=[_question("Walk through how you would design this.", "full_depth")])

    llm.openai_chat_generate = AsyncMock(side_effect=respond)
    generator = QuestionGenerator(llm_client=llm)
    request = GenerateQuestionsRequest(
        interview_session_id="session-1",
        parsed_jd=ParsedJDData(title="Engineer"),
    )

    result = await generator.generate(request)

    assert result.status == "success"
    assert result.count == 1
    assert result.l1_l2_count == 1
    assert isinstance(result.questions[0], GeneratedQuestion)
    assert result.questions[0].question == "Which statement is true?"
    assert result.screening_questions[0].question == "Which statement is true?"
    assert result.l1_l2_questions[0].question == "Walk through how you would design this."
    assert llm.openai_chat_generate.await_count == 2


@pytest.mark.asyncio
async def test_question_generator_l1_l2_only_skips_the_screening_set():
    llm = MagicMock()
    llm.openai_chat_generate = AsyncMock(
        return_value=MagicMock(response=[_question("Walk through the design.", "full_depth")])
    )
    generator = QuestionGenerator(llm_client=llm)
    request = GenerateQuestionsRequest(
        interview_session_id="job-1",
        parsed_jd=ParsedJDData(title="Engineer"),
        question_sets="l1_l2",
    )

    result = await generator.generate(request)

    assert result.status == "success"
    assert result.questions[0].question == "Walk through the design."
    assert result.screening_questions is None
    assert result.l1_l2_count == 1
    llm.openai_chat_generate.assert_awaited_once()


@pytest.mark.asyncio
async def test_question_generator_error_on_llm_failure():
    llm = MagicMock()
    llm.openai_chat_generate = AsyncMock(side_effect=RuntimeError("ollama down"))
    generator = QuestionGenerator(llm_client=llm)
    request = GenerateQuestionsRequest(
        interview_session_id="session-2",
        parsed_jd=ParsedJDData(title="Engineer"),
    )

    result = await generator.generate(request)

    assert result.status == "error"
    assert "ollama down" in result.error_message
