"""Generate candidate-specific screening questions (JD + resume fit) via AI core."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import httpx

from src.config.settings import settings
from src.models.application import Application
from src.models.job_description import JobDescription

__all__ = [
    "generate_candidate_screening_questions",
]


def _questions_service_url(path: str) -> str:
    base = settings.parsing_service_base_url.rstrip("/")
    return f"{base}/screening/questions{path}"


def _require_parsed_jd(job: JobDescription) -> dict[str, Any]:
    parsed_jd = job.parsed_jd
    if not isinstance(parsed_jd, dict) or not parsed_jd:
        raise ValueError(
            "Job is missing parsed JD data required for screening question generation"
        )
    return parsed_jd


def _require_job_fit(application: Application) -> dict[str, Any]:
    analysis = application.job_fit_analysis
    if not isinstance(analysis, dict) or not analysis:
        raise ValueError(
            "Candidate job-fit analysis is required before generating screening questions"
        )
    return analysis


def _normalize_question_list(raw_questions: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_questions, list):
        return []
    questions: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_questions, start=1):
        if isinstance(raw, dict):
            item = dict(raw)
            item.setdefault("id", index)
            questions.append(item)
        else:
            questions.append({"id": index, "question": str(raw)})
    return questions


def generate_candidate_screening_questions(
    *,
    interview_session_id: UUID | str,
    job: JobDescription,
    application: Application,
) -> dict[str, list[dict[str, Any]]]:
    """Call AI core and return both question sets for the session.

    ``screening`` is what the screening interviewer asks. ``l1_l2`` is the
    deeper set, kept for later rounds.
    """
    parsed_jd = _require_parsed_jd(job)
    job_fit_analysis = _require_job_fit(application)
    parsed_resume = (
        application.parsed_resume
        if isinstance(application.parsed_resume, dict)
        else None
    )

    body: dict[str, Any] = {
        "interview_session_id": str(interview_session_id),
        "parsed_jd": parsed_jd,
        "job_fit_analysis": job_fit_analysis,
        "question_sets": "both",
    }
    if parsed_resume:
        body["parsed_resume"] = parsed_resume

    url = _questions_service_url("/generate")
    try:
        # Two question sets are generated together; each LLM call can take
        # up to two minutes.
        with httpx.Client(timeout=300.0) as client:
            response = client.post(url, json=body)
            response.raise_for_status()
    except httpx.HTTPError as exc:
        raise ValueError(
            f"Screening question generation unavailable: {exc}"
        ) from exc

    data = response.json()
    if not isinstance(data, dict):
        raise ValueError("Invalid response from question generation service")

    if data.get("status") != "success":
        raise ValueError(
            data.get("error_message")
            or "Screening question generation did not succeed"
        )

    screening = _normalize_question_list(
        data.get("screening_questions") or data.get("questions")
    )
    l1_l2 = _normalize_question_list(data.get("l1_l2_questions"))
    if not screening or not l1_l2:
        raise ValueError("Question generation must return both a screening set and an L1/L2 set")

    return {"screening": screening, "l1_l2": l1_l2}
