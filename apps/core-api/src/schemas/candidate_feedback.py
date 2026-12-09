from datetime import datetime

from pydantic import BaseModel, Field


class FeedbackLinkResponse(BaseModel):
    url: str


class PublicFeedbackForm(BaseModel):
    """What the public feedback page shows before the candidate submits."""

    organization_name: str | None = None
    job_title: str | None = None
    candidate_first_name: str | None = None
    submitted: bool = False


Rating = Field(default=None, ge=1, le=5)


class SubmitCandidateFeedbackRequest(BaseModel):
    overall_rating: int = Field(..., ge=1, le=5)
    communication_rating: int | None = Rating
    question_clarity_rating: int | None = Rating
    audio_timing_rating: int | None = Rating
    difficulties: str | None = Field(default=None, max_length=2000)
    comments: str | None = Field(default=None, max_length=2000)


class CandidateFeedbackItem(BaseModel):
    attempt: int
    overall_rating: int
    communication_rating: int | None = None
    question_clarity_rating: int | None = None
    audio_timing_rating: int | None = None
    difficulties: str | None = None
    comments: str | None = None
    submitted_at: datetime
