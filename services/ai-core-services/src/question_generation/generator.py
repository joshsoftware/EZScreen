import asyncio
import json
from typing import Any, Optional

from src.core.logger import logger
from src.llm.client import OllamaClient
from src.question_generation.match_context import neutral_job_fit_analysis
from src.question_generation.prompt_builder import question_prompt_builder
from src.question_generation.question_parsing import parse_questions
from src.question_generation.schemas import (
    GenerateQuestionsRequest,
    GenerateQuestionsResponse,
    GeneratedQuestion,
)


class QuestionGenerator:
    """Orchestrates the question generation pipeline."""

    def __init__(self, llm_client: Optional[OllamaClient] = None):
        self.llm_client = llm_client or OllamaClient()

    async def _call_llm(self, prompt: str, *, log_extra: dict[str, Any]) -> list[GeneratedQuestion]:
        logger.info("Sending question generation prompt to LLM", extra=log_extra)
        response = await self.llm_client.openai_chat_generate(
            prompt=prompt, temperature=0.3, timeout=120.0
        )
        return parse_questions(response.response)

    async def generate(self, request: GenerateQuestionsRequest) -> GenerateQuestionsResponse:
        """Generate the deeper L1/L2 set, and for a screening also the short set."""
        log_extra = {"interview_session_id": request.interview_session_id}
        try:
            match_result = request.job_fit_analysis or neutral_job_fit_analysis(
                request.parsed_jd
            )
            l1_prompt = question_prompt_builder.build(
                parsed_jd=request.parsed_jd,
                match_result=match_result,
                parsed_resume=request.parsed_resume,
            )
            if request.question_sets == "l1_l2":
                l1_questions = await self._call_llm(l1_prompt, log_extra=log_extra)
                logger.info(
                    "Successfully generated L1/L2 interview questions",
                    extra={**log_extra, "l1_l2_count": len(l1_questions)},
                )
                return GenerateQuestionsResponse(
                    interview_session_id=request.interview_session_id,
                    status="success",
                    questions=l1_questions,
                    l1_l2_questions=l1_questions,
                    count=len(l1_questions),
                    l1_l2_count=len(l1_questions),
                )

            screening_prompt = question_prompt_builder.build_screening(
                parsed_jd=request.parsed_jd,
                match_result=match_result,
                parsed_resume=request.parsed_resume,
            )
            screening_questions, l1_questions = await asyncio.gather(
                self._call_llm(screening_prompt, log_extra={**log_extra, "set": "screening"}),
                self._call_llm(l1_prompt, log_extra={**log_extra, "set": "l1_l2"}),
            )
            logger.info(
                "Successfully generated screening and L1/L2 interview questions",
                extra={
                    **log_extra,
                    "count": len(screening_questions),
                    "l1_l2_count": len(l1_questions),
                },
            )
            return GenerateQuestionsResponse(
                interview_session_id=request.interview_session_id,
                status="success",
                questions=screening_questions,
                screening_questions=screening_questions,
                l1_l2_questions=l1_questions,
                count=len(screening_questions),
                l1_l2_count=len(l1_questions),
            )
        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse question generation JSON output: {e}", extra=log_extra)
            return GenerateQuestionsResponse(
                interview_session_id=request.interview_session_id,
                status="error",
                error_message=f"LLM returned invalid JSON: {str(e)}",
            )
        except Exception as e:
            logger.error(f"Unexpected error during question generation: {e}", extra=log_extra)
            return GenerateQuestionsResponse(
                interview_session_id=request.interview_session_id,
                status="error",
                error_message=str(e),
            )


question_generator = QuestionGenerator()
