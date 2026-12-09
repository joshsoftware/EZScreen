"""Public candidate feedback form, opened from the link the AI interviewer
posts in the meeting chat. No login: the signed token is the access."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

from src.api.deps import DbSession
from src.schemas.candidate_feedback import PublicFeedbackForm, SubmitCandidateFeedbackRequest
from src.schemas.interview_analysis import SuccessMessageResponse
from src.services import candidate_feedback_service as feedback_service

router = APIRouter(prefix="/public/feedback", tags=["Public Candidate Feedback"])


@router.get("/{token}", response_model=PublicFeedbackForm, summary="Load a candidate feedback form")
def get_feedback_form(token: str, db: DbSession) -> PublicFeedbackForm:
    try:
        return feedback_service.get_public_form(db, token)
    except feedback_service.InvalidFeedbackLink as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.post(
    "/{token}",
    response_model=SuccessMessageResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Submit candidate feedback on an AI screening",
)
def submit_feedback(
    token: str, body: SubmitCandidateFeedbackRequest, db: DbSession
) -> SuccessMessageResponse:
    try:
        feedback_service.submit(db, token, body)
    except feedback_service.InvalidFeedbackLink as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except feedback_service.FeedbackAlreadySubmitted as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return SuccessMessageResponse(message="Thank you for your feedback.")
