"""Interview screening transcript and evaluation schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from src.schemas.candidate_feedback import CandidateFeedbackItem


EvaluationDecision = Literal["ASK_FOLLOW_UP", "NEXT_QUESTION", "REPEAT_QUESTION"]


class SuccessMessageResponse(BaseModel):
    success: bool = True
    message: str


class InterviewAnalysisResponse(BaseModel):
    """HR-facing screening analysis report for a completed (or in-progress) session."""

    id: UUID
    interview_session_id: UUID
    application_id: UUID
    interview_type: str | None = None
    recording_url: str | None = None
    # Why there is or isn't a recording, so the page can say so instead of
    # hiding the section (Bug-49): available | processing | failed | missing | none
    recording_status: str | None = None
    recording_note: str | None = None
    analysis_result: dict[str, Any] | None = None
    question_answer: list[Any] | dict[str, Any] | None = None
    conversation_transcript: list[Any] = Field(default_factory=list)
    session_status: str
    scheduled_at: datetime | None = None
    completed_at: datetime | None = None
    gmeet_link: str | None = None
    questions_planned: int = 0
    # HR re-scored the saved answers: newest last.
    re_evaluations: list[dict[str, Any]] = Field(default_factory=list)
    # The candidate's optional feedback on this screening attempt.
    candidate_feedback: CandidateFeedbackItem | None = None
    created_at: datetime


class CorrectedScreeningAnswer(BaseModel):
    """HR's correction of an answer the speech-to-text misheard."""

    question_id: int = Field(..., ge=1)
    candidate_answer: str | None = Field(default=None, max_length=8000)
    # By position; None keeps that follow-up answer as saved.
    follow_up_answers: list[str | None] | None = None


class ReEvaluateScreeningRequest(BaseModel):
    answers: list[CorrectedScreeningAnswer] = Field(default_factory=list)


class QaFollowUpItem(BaseModel):
    bot_speech: str = Field(..., min_length=1)
    candidate_answer: str = Field(..., min_length=1)


class SaveQaTranscriptRequest(BaseModel):
    question_id: int = Field(..., ge=1)
    bot_speech: str = Field(..., min_length=1)
    candidate_answer: str = Field(..., min_length=1)
    follow_ups: list[QaFollowUpItem] = Field(default_factory=list)


class EvaluationFollowUpItem(BaseModel):
    follow_up_question: str = Field(..., min_length=1)
    follow_up_answer: str = Field(..., min_length=1)
    score: float = Field(..., ge=0, le=10)
    coverage_percent: float = Field(..., ge=0, le=100)
    keywords_found: list[str] = Field(default_factory=list)
    keywords_missing: list[str] = Field(default_factory=list)
    decision: EvaluationDecision
    feedback: str = Field(..., min_length=1)


class SaveEvaluationRequest(BaseModel):
    question_id: int = Field(..., ge=1)
    category: str = Field(default="must_have_matched")
    question: str = Field(..., min_length=1)
    candidate_answer: str = Field(..., min_length=1)
    score: float = Field(..., ge=0, le=10)
    coverage_percent: float = Field(..., ge=0, le=100)
    keywords_found: list[str] = Field(default_factory=list)
    keywords_missing: list[str] = Field(default_factory=list)
    decision: EvaluationDecision
    feedback: str = Field(..., min_length=1)
    follow_ups: list[EvaluationFollowUpItem] = Field(default_factory=list)


class SaveEvaluationSummaryRequest(BaseModel):
    raw_must_have_score: float = Field(default=0.0)
    raw_domain_expertise_score: float = Field(default=0.0)
    raw_good_to_have_score: float = Field(default=0.0)
    raw_lacking_skill_score: float = Field(default=0.0)
    total_score: float = Field(..., ge=0)
    max_possible_score: float = Field(..., gt=0)
    overall_score: float = Field(..., ge=0, le=10)
    final_recommendation: str
    # Why the interview ended (candidate_left, transport_disconnected, ...).
    termination_reason: str | None = None


class TranscriptFollowUpItem(BaseModel):
    interaction_type: str = Field(..., min_length=1)
    bot_speech: str = Field(..., min_length=1)
    # Empty when the candidate never answered, e.g. the closing message.
    candidate_answer: str = ""


class TranscriptInteractionItem(BaseModel):
    interaction_type: str = Field(..., min_length=1)
    bot_speech: str = Field(..., min_length=1)
    candidate_answer: str = ""
    question_id: int | None = Field(default=None, ge=1)
    follow_ups: list[TranscriptFollowUpItem] = Field(default_factory=list)


class SaveTranscriptRequest(BaseModel):
    interview_metadata: list[TranscriptInteractionItem] = Field(..., min_length=1)
