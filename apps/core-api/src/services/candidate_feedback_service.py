"""Candidate feedback on AI screening interviews.

At the end of the interview ai-core asks for a feedback link and posts it in
the meeting chat. The link carries a signed token naming the session and
screening attempt, so nothing is stored until the candidate submits, and the
same link is returned however often it is asked for.

The chat message vanishes when the meeting ends, so once the final summary is
saved the candidate is also emailed a thank-you note with the same link.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import uuid
from copy import deepcopy

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.config.settings import settings
from src.models.candidate_feedback import CandidateFeedback
from src.models.interview_session import InterviewSession
from src.schemas.candidate_feedback import (
    CandidateFeedbackItem,
    PublicFeedbackForm,
    SubmitCandidateFeedbackRequest,
)
from src.services.email_service import CandidateFeedbackEmailPayload
from src.services.recording_import_service import attempt_number

logger = logging.getLogger(__name__)

# interview_metadata key: attempts whose thank-you / feedback email was sent.
FEEDBACK_EMAIL_SENT_KEY = "feedback_email_sent_attempts"


class InvalidFeedbackLink(LookupError):
    """The token is malformed, forged, or names a session that no longer exists."""


class FeedbackAlreadySubmitted(ValueError):
    pass


def _signature(session_id: uuid.UUID, attempt: int) -> str:
    digest = hmac.new(
        settings.jwt_secret.encode(),
        f"candidate-feedback:{session_id}:{attempt}".encode(),
        hashlib.sha256,
    ).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")[:32]


def make_token(session_id: uuid.UUID, attempt: int) -> str:
    return f"{session_id.hex}-{attempt}-{_signature(session_id, attempt)}"


def parse_token(token: str) -> tuple[uuid.UUID, int]:
    try:
        session_hex, attempt_text, signature = token.split("-", 2)
        session_id = uuid.UUID(hex=session_hex)
        attempt = int(attempt_text)
    except (ValueError, AttributeError) as exc:
        raise InvalidFeedbackLink("This feedback link is not valid.") from exc
    if attempt < 1 or not hmac.compare_digest(signature, _signature(session_id, attempt)):
        raise InvalidFeedbackLink("This feedback link is not valid.")
    return session_id, attempt


def current_attempt(session: InterviewSession) -> int:
    meta = session.interview_metadata if isinstance(session.interview_metadata, dict) else {}
    return attempt_number(meta)


def feedback_url(session: InterviewSession) -> str:
    token = make_token(session.id, current_attempt(session))
    return f"{settings.frontend_base_url.rstrip('/')}/feedback/{token}"


def _session_for_token(db: Session, token: str) -> tuple[InterviewSession, int]:
    session_id, attempt = parse_token(token)
    session = db.get(InterviewSession, session_id)
    if session is None:
        raise InvalidFeedbackLink("This feedback link is not valid.")
    return session, attempt


def _existing(db: Session, session_id: uuid.UUID, attempt: int) -> CandidateFeedback | None:
    return db.scalars(
        select(CandidateFeedback).where(
            CandidateFeedback.interview_session_id == session_id,
            CandidateFeedback.attempt == attempt,
        )
    ).first()


def get_public_form(db: Session, token: str) -> PublicFeedbackForm:
    session, attempt = _session_for_token(db, token)
    application = session.application
    job = application.job_description if application is not None else None
    organization = job.organization if job is not None else None
    candidate = application.candidate if application is not None else None
    return PublicFeedbackForm(
        organization_name=getattr(organization, "name", None),
        job_title=getattr(job, "title", None),
        candidate_first_name=getattr(candidate, "first_name", None),
        submitted=_existing(db, session.id, attempt) is not None,
    )


def _clean(text: str | None) -> str | None:
    cleaned = (text or "").strip()
    return cleaned or None


def submit(db: Session, token: str, body: SubmitCandidateFeedbackRequest) -> None:
    session, attempt = _session_for_token(db, token)
    if _existing(db, session.id, attempt) is not None:
        raise FeedbackAlreadySubmitted("Feedback for this interview was already submitted.")
    db.add(
        CandidateFeedback(
            interview_session_id=session.id,
            attempt=attempt,
            overall_rating=body.overall_rating,
            communication_rating=body.communication_rating,
            question_clarity_rating=body.question_clarity_rating,
            audio_timing_rating=body.audio_timing_rating,
            difficulties=_clean(body.difficulties),
            comments=_clean(body.comments),
        )
    )
    db.commit()


def feedback_for_current_attempt(
    db: Session, session: InterviewSession
) -> CandidateFeedbackItem | None:
    row = _existing(db, session.id, current_attempt(session))
    if row is None:
        return None
    return CandidateFeedbackItem(
        attempt=row.attempt,
        overall_rating=row.overall_rating,
        communication_rating=row.communication_rating,
        question_clarity_rating=row.question_clarity_rating,
        audio_timing_rating=row.audio_timing_rating,
        difficulties=row.difficulties,
        comments=row.comments,
        submitted_at=row.submitted_at,
    )


def _candidate_answered(session: InterviewSession) -> bool:
    """True once at least one screening answer was saved (not a no-show)."""
    analysis = session.analysis
    if analysis is None:
        return False
    if isinstance(analysis.question_answer, list) and analysis.question_answer:
        return True
    result = analysis.analysis_result if isinstance(analysis.analysis_result, dict) else {}
    evaluations = result.get("evaluations")
    return isinstance(evaluations, list) and bool(evaluations)


def claim_feedback_email(
    db: Session, session: InterviewSession
) -> CandidateFeedbackEmailPayload | None:
    """The thank-you email to send for this attempt, or None.

    Sent once per attempt, only to a candidate who answered, and not after
    they already gave feedback from the meeting chat. The attempt is marked
    as emailed here (committed) so a repeated summary save can't send twice.
    """
    if not settings.candidate_feedback_email_enabled or not _candidate_answered(session):
        return None
    attempt = current_attempt(session)
    meta = deepcopy(session.interview_metadata) if isinstance(session.interview_metadata, dict) else {}
    sent = meta.get(FEEDBACK_EMAIL_SENT_KEY)
    sent = [item for item in sent if isinstance(item, int)] if isinstance(sent, list) else []
    if attempt in sent or _existing(db, session.id, attempt) is not None:
        return None

    application = session.application
    candidate = application.candidate if application is not None else None
    email = (getattr(candidate, "email", None) or "").strip()
    if not email:
        logger.warning("No candidate email for the feedback email (session %s)", session.id)
        return None
    job = application.job_description if application is not None else None
    organization = job.organization if job is not None else None

    meta[FEEDBACK_EMAIL_SENT_KEY] = [*sent, attempt]
    session.interview_metadata = meta
    db.add(session)
    db.commit()
    return CandidateFeedbackEmailPayload(
        to_email=email,
        candidate_name=(getattr(candidate, "first_name", None) or "there").strip() or "there",
        job_title=getattr(job, "title", None) or "the role",
        feedback_url=feedback_url(session),
        organization_name=getattr(organization, "name", None),
    )
