"""Schedule AI screening interview sessions."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.attributes import flag_modified

from src.config.settings import settings
from src.models.application import Application
from src.models.enums import (
    ApplicationStatus,
    InterviewStatus,
    InterviewType,
    TimelineActorType,
    TimelineEventType,
)
from src.models.interview_session import InterviewSession
from src.schemas.interview_session import (
    InterviewSessionResponse,
    PreviousInterviewAttempt,
    RescheduleInterviewSessionRequest,
    ScheduleInterviewSessionRequest,
)
from src.services.application_timeline_service import (
    append_timeline_event,
    assert_job_fit_ready,
    assert_not_terminal,
    timeline_event_types,
)
from src.services.bot_dispatch_service import abort_screening_session, dispatch_screening_bot
from src.services.candidate_email_masking import (
    default_additional_invite_emails,
    mask_email_for_application,
    masking_enabled,
)
from src.services.email_service import (
    ScreeningInvitePayload,
    ScreeningInviteResult,
    send_screening_invite,
)
from src.services.meet_link_service import (
    ScreeningMeetResult,
    cancel_screening_meet,
    create_screening_meet,
    move_screening_meet,
)
from src.services.recording_import_service import (
    attempt_number,
    new_import_state,
    previous_attempts,
)
from src.services.storage_service import create_presigned_recording_url
from src.services.session_question_service import generate_candidate_screening_questions

logger = logging.getLogger(__name__)

__all__ = [
    "mark_missed_screenings",
    "schedule_interview_session",
    "reschedule_interview_session",
    "get_interview_session",
    "get_active_session_for_application",
    "interview_session_to_response",
    "update_interview_session_status",
    "mark_technical_failure",
]

_ACTIVE_SESSION_STATUSES = frozenset(
    {
        InterviewStatus.scheduled,
        InterviewStatus.rescheduled,
        InterviewStatus.in_progress,
    }
)

# Ended without an interview; HR can book the same session again.
_RETRYABLE_SESSION_STATUSES = frozenset(
    {
        InterviewStatus.failed,
        InterviewStatus.no_show,
        # HR cancelled it; booking it again is allowed.
        InterviewStatus.cancelled,
    }
)


# A screening must start at least this far ahead: the AI interviewer prepares
# its spoken greeting before it joins, and a last-minute booking leaves the
# candidate in silence while that happens.
SCREENING_MIN_LEAD_MINUTES = 5


def _assert_enough_lead_time(scheduled_at: datetime) -> None:
    earliest = datetime.now(timezone.utc) + timedelta(minutes=SCREENING_MIN_LEAD_MINUTES)
    if scheduled_at.astimezone(timezone.utc) < earliest:
        raise ValueError(
            f"Book the screening at least {SCREENING_MIN_LEAD_MINUTES} minutes from now, "
            "so the AI interviewer is ready when the candidate joins."
        )


def _scored_answer_count(session: InterviewSession) -> int:
    analysis = session.analysis
    result = analysis.analysis_result if analysis is not None else None
    evaluations = result.get("evaluations") if isinstance(result, dict) else None
    return len(evaluations) if isinstance(evaluations, list) else 0


# ai-core's termination reasons for an interview a problem on our side cut
# short while the candidate was still answering (persistence.RESCHEDULE_REASONS).
_RESCHEDULE_TERMINATION_REASONS = frozenset({"speech_service_unavailable"})


def _ended_by_our_outage(session: InterviewSession) -> bool:
    """The speech service (e.g. Groq's daily quota) stopped hearing the
    candidate mid-interview, so the result isn't the candidate's."""
    analysis = session.analysis
    result = analysis.analysis_result if analysis is not None else None
    summary = result.get("final_summary") if isinstance(result, dict) else None
    reason = summary.get("termination_reason") if isinstance(summary, dict) else None
    return reason in _RESCHEDULE_TERMINATION_REASONS


def _archived_attempt(session: InterviewSession, prior_meta: dict[str, Any]) -> dict[str, Any]:
    """The attempt being rescheduled, kept so HR can still replay its recording."""
    bot_id = prior_meta.get("bot_id") if isinstance(prior_meta.get("bot_id"), str) else None
    state = prior_meta.get("recording_import")
    state = dict(state) if isinstance(state, dict) else None
    recording_key = session.analysis.recording_url if session.analysis is not None else None
    if recording_key:
        state = {**(state or {}), "status": "complete", "s3_key": recording_key, "last_error": None}
    elif state is None and bot_id and session.status not in {
        InterviewStatus.failed,
        InterviewStatus.cancelled,
    }:
        # The bot's `ended` webhook (which queues the copy) hasn't arrived and
        # will no longer find this booking, or the bot is being removed now:
        # queue the copy here. Retries cover Attendee still finishing the file.
        state = new_import_state(
            bot_id=bot_id,
            import_after=datetime.now(timezone.utc)
            + timedelta(seconds=settings.recording_import_retry_seconds),
        )
    transcript = prior_meta.get("conversation_transcript")
    return {
        "attempt": attempt_number(prior_meta),
        "status": session.status.value,
        "scheduled_at": session.scheduled_at.isoformat() if session.scheduled_at else None,
        "ended_at": (session.completed_at or datetime.now(timezone.utc)).isoformat(),
        "bot_id": bot_id,
        "recording_import": state,
        # The new booking's metadata replaces this one; keep what was said.
        "conversation_transcript": transcript if isinstance(transcript, list) else [],
    }


_TERMINAL_SESSION_STATUSES = frozenset(
    {
        InterviewStatus.completed,
        InterviewStatus.no_show,
        InterviewStatus.cancelled,
        # A failed session's bot is removed from the meeting; the resulting
        # "left" webhook must not report it as completed.
        InterviewStatus.failed,
    }
)

_SESSION_STATUS_TIMELINE_EVENTS = {
    InterviewStatus.in_progress: TimelineEventType.screening_in_progress,
    InterviewStatus.completed: TimelineEventType.screening_completed,
    InterviewStatus.no_show: TimelineEventType.screening_no_show,
    InterviewStatus.cancelled: TimelineEventType.screening_cancelled,
    InterviewStatus.failed: TimelineEventType.screening_failed,
}


def get_interview_session(db: Session, session_id: UUID) -> InterviewSession | None:
    stmt = (
        select(InterviewSession)
        .options(
            selectinload(InterviewSession.application).selectinload(
                Application.job_description
            )
        )
        .where(InterviewSession.id == session_id)
    )
    return db.scalar(stmt)


def interview_session_to_response(session: InterviewSession) -> InterviewSessionResponse:
    meta = session.interview_metadata if isinstance(session.interview_metadata, dict) else {}
    gmeet = meta.get("gmeet_link") if isinstance(meta.get("gmeet_link"), str) else None
    raw_extra = meta.get("additional_emails")
    if not isinstance(raw_extra, list):
        raw_extra = meta.get("attendees")
    additional = (
        [email for email in raw_extra if isinstance(email, str)]
        if isinstance(raw_extra, list)
        else []
    )
    bot_id = meta.get("bot_id") if isinstance(meta.get("bot_id"), str) else None
    bot_status = meta.get("bot_status") if isinstance(meta.get("bot_status"), str) else None
    return InterviewSessionResponse(
        id=session.id,
        application_id=session.application_id,
        scheduled_by=session.scheduled_by,
        interview_type=session.interview_type.value,
        status=session.status.value,
        scheduled_at=session.scheduled_at,
        comment=session.comment,
        interview_metadata=session.interview_metadata,
        gmeet_link=gmeet,
        bot_id=bot_id,
        bot_status=bot_status,
        additional_emails=additional,
        generated_questions=session.generated_questions,
        attempt_number=attempt_number(meta),
        previous_attempts=[_previous_attempt_response(item) for item in previous_attempts(meta)],
        created_at=session.created_at,
    )


def _previous_attempt_response(item: dict[str, Any]) -> PreviousInterviewAttempt:
    state = item.get("recording_import") if isinstance(item.get("recording_import"), dict) else {}
    key = state.get("s3_key") if state.get("status") == "complete" else None
    return PreviousInterviewAttempt(
        attempt=item.get("attempt") if isinstance(item.get("attempt"), int) else 1,
        status=str(item.get("status") or "unknown"),
        scheduled_at=item.get("scheduled_at"),
        ended_at=item.get("ended_at"),
        recording_url=create_presigned_recording_url(key) if isinstance(key, str) and key else None,
        recording_status=state.get("status") if isinstance(state.get("status"), str) else None,
        conversation_transcript=(
            item["conversation_transcript"]
            if isinstance(item.get("conversation_transcript"), list)
            else []
        ),
    )


def _has_active_session(db: Session, application_id: UUID) -> bool:
    stmt = select(InterviewSession.id).where(
        InterviewSession.application_id == application_id,
        InterviewSession.status.in_(_ACTIVE_SESSION_STATUSES),
    )
    return db.scalar(stmt) is not None


def _candidate_label(application: Application) -> str:
    candidate = application.candidate
    if candidate is None:
        return "Candidate"
    parts = [
        (candidate.first_name or "").strip(),
        (candidate.last_name or "").strip(),
    ]
    name = " ".join(p for p in parts if p)
    return name or candidate.email or "Candidate"


def _resume_personal_email(application: Application) -> str | None:
    parsed = application.parsed_resume
    if not isinstance(parsed, dict):
        return None
    personal = parsed.get("personal_info")
    if not isinstance(personal, dict):
        return None
    value = personal.get("email")
    if isinstance(value, str) and "@" in value.strip():
        return value.strip().lower()
    return None


def _attendee_emails(
    application: Application,
    additional_emails: list[str],
) -> list[str]:
    """Build Meet / invite recipients.

    In dev with ``SCREENING_INVITE_OVERRIDE_EMAIL``, the candidate address is
    rewritten to the staging sink (``sink+candidate_at_domain@…``) so invites
    never go to the real resume email.
    """
    emails: list[str] = []
    candidate = application.candidate
    if candidate is not None and isinstance(candidate.email, str) and candidate.email.strip():
        stored = candidate.email.strip().lower()
        if masking_enabled():
            source = _resume_personal_email(application) or stored
            masked = mask_email_for_application(source, application.id)
            if masked:
                emails.append(masked)
        else:
            emails.append(stored)
    for email in additional_emails:
        if isinstance(email, str) and email.strip():
            emails.append(email.strip().lower())
    # Dev only: add configured staging mailbox(es) as extra recipients.
    emails.extend(default_additional_invite_emails())
    return list(dict.fromkeys(emails))


def get_active_session_for_application(
    db: Session,
    application_id: UUID,
) -> InterviewSession | None:
    stmt = (
        select(InterviewSession)
        .options(
            selectinload(InterviewSession.application).selectinload(
                Application.job_description
            )
        )
        .where(
            InterviewSession.application_id == application_id,
            InterviewSession.status.in_(_ACTIVE_SESSION_STATUSES),
        )
        .order_by(InterviewSession.created_at.desc())
    )
    return db.scalars(stmt).first()


def _assert_schedulable(
    db: Session,
    *,
    application: Application,
    scheduled_at: datetime,
) -> set[str]:
    types = timeline_event_types(db, application.id)
    assert_not_terminal(application, types)

    if application.status != ApplicationStatus.applied:
        raise ValueError("Only applications in HR review can be scheduled")

    assert_job_fit_ready(
        application,
        types,
        message="Job fit must complete before scheduling screening",
    )

    if "under_hr_review" not in types:
        raise ValueError("Application must be under HR review before scheduling")

    if "screening_scheduled" in types or _has_active_session(db, application.id):
        raise ValueError("Screening is already scheduled for this application")

    _assert_enough_lead_time(scheduled_at)

    return types


def _assert_reschedulable(
    db: Session,
    *,
    application: Application,
    session: InterviewSession,
    scheduled_at: datetime,
) -> None:
    types = timeline_event_types(db, application.id)
    assert_not_terminal(application, types)
    if "screening_scheduled" not in types:
        raise ValueError("Screening must be scheduled before it can be rescheduled")

    # Decided by this session's own state, not the whole timeline, so an
    # earlier attempt (completed / in progress) can't block a later one.
    scored = _scored_answer_count(session)
    if session.status in {InterviewStatus.scheduled, InterviewStatus.rescheduled}:
        pass  # not started yet
    elif session.status in _RETRYABLE_SESSION_STATUSES:
        pass  # failed / no-show: book it again
    elif session.status == InterviewStatus.in_progress and scored == 0:
        pass  # bot is in the meeting but nothing answered yet; it gets removed
    elif session.status == InterviewStatus.completed and scored == 0:
        pass  # ran but nothing scored (silence, left, all skipped)
    elif session.status == InterviewStatus.completed and _ended_by_our_outage(session):
        pass  # the speech service stopped hearing the candidate; retake it
    elif session.status == InterviewStatus.in_progress:
        raise ValueError("The screening is underway and can no longer be rescheduled")
    else:
        raise ValueError("Only active screening sessions can be rescheduled")

    # A finished attempt may have moved the application on to
    # interview_completed; rejected / shortlisted were refused above.
    allowed_statuses = {ApplicationStatus.interview_scheduled, ApplicationStatus.interview_completed}
    if application.status not in allowed_statuses:
        raise ValueError("Application is not in a scheduled screening state")

    _assert_enough_lead_time(scheduled_at)


def _resolve_meet(
    *,
    scheduled_at: datetime,
    duration_minutes: int,
    time_zone: str | None,
    attendees: list[str],
    job_title: str,
    candidate_name: str,
    gmeet_link: str | None = None,
) -> ScreeningMeetResult:
    if gmeet_link:
        return {
            "gmeet_link": gmeet_link,
            "duration_minutes": duration_minutes,
            "provider": "manual",
            "meet_space_name": None,
            "meeting_code": None,
            "time_zone": time_zone,
            "attendees": attendees,
            "calendar_event_id": None,
            "calendar_html_link": None,
        }
    return create_screening_meet(
        scheduled_at=scheduled_at,
        duration_minutes=duration_minutes,
        time_zone=time_zone,
        attendees=attendees,
        event_summary=f"EZScreen Screening — {job_title}",
        event_description=(
            f"AI screening interview for {candidate_name} ({job_title})."
        ),
    )


def _resolve_meet_from_schedule_body(
    *,
    body: ScheduleInterviewSessionRequest,
    attendees: list[str],
    job_title: str,
    candidate_name: str,
) -> ScreeningMeetResult:
    return _resolve_meet(
        scheduled_at=body.scheduled_at,
        duration_minutes=body.duration_minutes,
        time_zone=body.time_zone,
        attendees=attendees,
        job_title=job_title,
        candidate_name=candidate_name,
        gmeet_link=body.gmeet_link,
    )


def _scheduling_timeline_metadata(
    *,
    session_id: UUID,
    body: ScheduleInterviewSessionRequest | RescheduleInterviewSessionRequest,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    return {
        "interview_session_id": str(session_id),
        "scheduled_at": body.scheduled_at.isoformat(),
        "gmeet_link": metadata["gmeet_link"],
        "duration_minutes": body.duration_minutes,
        "provider": metadata["provider"],
        "attendees": metadata["attendees"],
        "additional_emails": metadata["additional_emails"],
        **(
            {"calendar_event_id": metadata["calendar_event_id"]}
            if metadata.get("calendar_event_id")
            else {}
        ),
        **(
            {"calendar_html_link": metadata["calendar_html_link"]}
            if metadata.get("calendar_html_link")
            else {}
        ),
        **({"time_zone": metadata["time_zone"]} if metadata.get("time_zone") else {}),
    }


def _build_session_metadata(
    *,
    meet: ScreeningMeetResult,
    body: ScheduleInterviewSessionRequest | RescheduleInterviewSessionRequest,
    attendees: list[str],
) -> dict[str, Any]:
    metadata: dict[str, Any] = {
        "gmeet_link": meet["gmeet_link"],
        "duration_minutes": meet["duration_minutes"],
        "provider": meet["provider"],
        "meet_space_name": meet.get("meet_space_name"),
        "meeting_code": meet.get("meeting_code"),
        "attendees": meet.get("attendees") or attendees,
        "additional_emails": [str(email) for email in body.additional_emails],
    }
    if meet.get("calendar_event_id"):
        metadata["calendar_event_id"] = meet["calendar_event_id"]
    if meet.get("calendar_html_link"):
        metadata["calendar_html_link"] = meet["calendar_html_link"]
    if meet.get("time_zone"):
        metadata["time_zone"] = meet["time_zone"]
    elif body.time_zone:
        metadata["time_zone"] = body.time_zone
    return metadata


def _persist_scheduled_session(
    db: Session,
    *,
    application: Application,
    actor_id: UUID,
    body: ScheduleInterviewSessionRequest,
    metadata: dict[str, Any],
    session_id: UUID,
    generated_questions: list[dict[str, Any]] | dict[str, Any],
) -> InterviewSession:
    session = InterviewSession(
        id=session_id,
        application_id=application.id,
        scheduled_by=actor_id,
        interview_type=InterviewType.screening_ai,
        status=InterviewStatus.scheduled,
        scheduled_at=body.scheduled_at,
        comment=body.comment,
        interview_metadata=metadata,
        generated_questions=generated_questions,
    )
    db.add(session)
    db.flush()

    from_status = application.status
    application.status = ApplicationStatus.interview_scheduled
    db.add(application)

    append_timeline_event(
        db,
        application=application,
        event_type=TimelineEventType.screening_scheduled,
        actor_id=actor_id,
        actor_type=TimelineActorType.user,
        from_status=from_status,
        to_status=ApplicationStatus.interview_scheduled,
        metadata={
            **_scheduling_timeline_metadata(
                session_id=session.id,
                body=body,
                metadata=metadata,
            ),
        },
    )
    return session


def _send_invite_and_timeline(
    db: Session,
    *,
    application: Application,
    session: InterviewSession,
    candidate_name: str,
    job_title: str,
    body: ScheduleInterviewSessionRequest | RescheduleInterviewSessionRequest,
    metadata: dict[str, Any],
) -> ScreeningInviteResult:
    invite = send_screening_invite(
        ScreeningInvitePayload(
            to_emails=list(metadata["attendees"]),
            candidate_name=candidate_name,
            job_title=job_title,
            scheduled_at=body.scheduled_at,
            duration_minutes=body.duration_minutes,
            gmeet_link=metadata["gmeet_link"],
            time_zone=metadata.get("time_zone"),
            comment=body.comment,
        )
    )
    append_timeline_event(
        db,
        application=application,
        event_type=TimelineEventType.invite_sent,
        actor_type=TimelineActorType.system,
        from_status=ApplicationStatus.interview_scheduled,
        to_status=ApplicationStatus.interview_scheduled,
        metadata={
            "interview_session_id": str(session.id),
            "gmeet_link": metadata["gmeet_link"],
            "recipients": invite.get("recipients") or [],
            "email_mode": invite.get("mode"),
            "sent": bool(invite.get("sent")),
            **({"reason": invite["reason"]} if invite.get("reason") else {}),
        },
    )
    return invite


def _apply_bot_dispatch_metadata(
    metadata: dict[str, Any],
    dispatch_result: dict[str, Any],
) -> dict[str, Any]:
    updated = dict(metadata)
    updated["bot_dispatch"] = dispatch_result
    if dispatch_result.get("status") == "success":
        updated["bot_id"] = dispatch_result.get("bot_id")
        updated["bot_status"] = dispatch_result.get("bot_status")
        if dispatch_result.get("dispatched_at"):
            updated["bot_dispatched_at"] = dispatch_result["dispatched_at"]
    return updated


def _dispatch_bot_for_session(
    db: Session,
    session: InterviewSession,
    *,
    meeting_url: str | None,
) -> None:
    """Call ai-core after the session row is committed so Attendee can read it."""
    result = dispatch_screening_bot(
        interview_session_id=session.id,
        meeting_url=meeting_url,
    )
    session.interview_metadata = _apply_bot_dispatch_metadata(
        session.interview_metadata if isinstance(session.interview_metadata, dict) else {},
        result,
    )
    db.add(session)
    db.commit()
    db.refresh(session)


def schedule_interview_session(
    db: Session,
    *,
    application: Application,
    actor_id: UUID,
    body: ScheduleInterviewSessionRequest,
) -> InterviewSession:
    _assert_schedulable(db, application=application, scheduled_at=body.scheduled_at)

    job = application.job_description
    if job is None:
        raise ValueError("Job not found for application")
    job_title = job.title or "Role"
    candidate_name = _candidate_label(application)
    attendees = _attendee_emails(application, list(body.additional_emails))

    # Generate before Meet/invite so a failed LLM call does not leave calendar clutter.
    session_id = uuid4()
    generated_questions = generate_candidate_screening_questions(
        interview_session_id=session_id,
        job=job,
        application=application,
    )

    meet = _resolve_meet_from_schedule_body(
        body=body,
        attendees=attendees,
        job_title=job_title,
        candidate_name=candidate_name,
    )
    metadata = _build_session_metadata(meet=meet, body=body, attendees=attendees)
    session = _persist_scheduled_session(
        db,
        application=application,
        actor_id=actor_id,
        body=body,
        metadata=metadata,
        session_id=session_id,
        generated_questions=generated_questions,
    )
    _send_invite_and_timeline(
        db,
        application=application,
        session=session,
        candidate_name=candidate_name,
        job_title=job_title,
        body=body,
        metadata=metadata,
    )

    db.commit()
    db.refresh(session)

    _dispatch_bot_for_session(
        db,
        session,
        meeting_url=metadata.get("gmeet_link") if isinstance(metadata.get("gmeet_link"), str) else None,
    )
    return session


def reschedule_interview_session(
    db: Session,
    *,
    session: InterviewSession,
    actor_id: UUID,
    body: RescheduleInterviewSessionRequest,
) -> InterviewSession:
    application = session.application
    if application is None:
        application = db.get(Application, session.application_id)
    if application is None:
        raise ValueError("Application not found")

    _assert_reschedulable(
        db,
        application=application,
        session=session,
        scheduled_at=body.scheduled_at,
    )
    previous_status = application.status

    old_meta = session.interview_metadata if isinstance(session.interview_metadata, dict) else {}
    old_bot_id = old_meta.get("bot_id") if isinstance(old_meta.get("bot_id"), str) else None
    if session.status == InterviewStatus.in_progress:
        # The bot is in the meeting: stop that attempt (nothing is saved) and
        # take the bot out before this row is reused for the new booking.
        error = abort_screening_session(interview_session_id=session.id, bot_id=old_bot_id)
        if error:
            raise ValueError(error)
    elif old_bot_id and session.status in {InterviewStatus.scheduled, InterviewStatus.rescheduled}:
        # The old booking's bot hasn't joined yet: cancel it, or it still
        # joins the old meeting at the old time and runs up Attendee credits.
        error = abort_screening_session(interview_session_id=session.id, bot_id=old_bot_id)
        if error:
            # Don't block HR; the new booking still goes ahead.
            logger.warning(
                "Could not cancel the old screening bot on reschedule",
                extra={"session_id": str(session.id), "bot_id": old_bot_id, "error": error},
            )

    job = application.job_description
    job_title = job.title if job is not None else "Role"
    candidate_name = _candidate_label(application)
    attendees = _attendee_emails(application, list(body.additional_emails))

    prior_meta = (
        dict(session.interview_metadata)
        if isinstance(session.interview_metadata, dict)
        else {}
    )
    prior_scheduled_at = session.scheduled_at

    # Move the booking's Calendar event to the new time, so HR's and the
    # candidate's calendars show one event, not the old slot as well. A new
    # event is created only when there is none to move (manual / mock link,
    # or the event was deleted).
    old_event_id = prior_meta.get("calendar_event_id")
    if session.status == InterviewStatus.cancelled:
        # HR cancelled it and its event was deleted. Reviving that event sends
        # guests no new invitation (none at all at the same time), so book a
        # new event: everyone gets a fresh invite. Delete the old one again
        # first (silently; already gone is fine) in case the cancel couldn't,
        # so calendars never show the old slot next to the new one.
        if isinstance(old_event_id, str) and old_event_id:
            cancel_screening_meet(calendar_event_id=old_event_id, notify=False)
        old_event_id = None
    meet = (
        move_screening_meet(
            calendar_event_id=old_event_id,
            scheduled_at=body.scheduled_at,
            duration_minutes=body.duration_minutes,
            time_zone=body.time_zone,
            attendees=attendees,
            meet_space_name=prior_meta.get("meet_space_name"),
        )
        if isinstance(old_event_id, str) and old_event_id
        else None
    )
    if meet is None:
        meet = _resolve_meet(
            scheduled_at=body.scheduled_at,
            duration_minutes=body.duration_minutes,
            time_zone=body.time_zone,
            attendees=attendees,
            job_title=job_title,
            candidate_name=candidate_name,
        )
    metadata = _build_session_metadata(meet=meet, body=body, attendees=attendees)
    if prior_scheduled_at is not None:
        metadata["rescheduled_from"] = {
            "scheduled_at": prior_scheduled_at.isoformat(),
            "gmeet_link": prior_meta.get("gmeet_link"),
        }
    # Earlier attempts (and their recordings) stay with the session as
    # "Interview 1", "Interview 2", ...; the new booking is the next one.
    metadata["attempt_number"] = attempt_number(prior_meta)
    metadata["previous_attempts"] = previous_attempts(prior_meta)
    if session.status not in {InterviewStatus.scheduled, InterviewStatus.rescheduled}:
        metadata["previous_attempts"].append(_archived_attempt(session, prior_meta))
        metadata["attempt_number"] += 1

    # The earlier attempt scored nothing, failed (a technical failure HR
    # marked can have a few scored answers), or the speech service stopped
    # hearing the candidate; drop its analysis so the new attempt starts
    # fresh. Its recording and transcript were kept above.
    if session.analysis is not None and (
        _scored_answer_count(session) == 0
        or session.status == InterviewStatus.failed
        or _ended_by_our_outage(session)
    ):
        session.analysis = None  # delete-orphan removes the row

    session.scheduled_at = body.scheduled_at
    session.comment = body.comment
    session.scheduled_by = actor_id
    session.status = InterviewStatus.rescheduled
    # Always write it. Cancelling the old bot above makes Attendee report it
    # as "fatal_error", and ai-core can mark this row "failed" while we are
    # still here. This object still says "rescheduled" (loaded before that),
    # so without the flag the UPDATE skipped status and the new booking was
    # left "failed": its bot then joined and never started the interview.
    flag_modified(session, "status")
    # A retried failed / no-show attempt starts fresh.
    session.completed_at = None
    session.interview_metadata = metadata
    db.add(session)
    # A completed-but-empty attempt had moved the application on; book it again.
    application.status = ApplicationStatus.interview_scheduled
    db.add(application)

    append_timeline_event(
        db,
        application=application,
        event_type=TimelineEventType.screening_rescheduled,
        actor_id=actor_id,
        actor_type=TimelineActorType.user,
        from_status=previous_status,
        to_status=ApplicationStatus.interview_scheduled,
        metadata=_scheduling_timeline_metadata(
            session_id=session.id,
            body=body,
            metadata=metadata,
        ),
    )
    _send_invite_and_timeline(
        db,
        application=application,
        session=session,
        candidate_name=candidate_name,
        job_title=job_title,
        body=body,
        metadata=metadata,
    )

    db.commit()
    db.refresh(session)

    _dispatch_bot_for_session(
        db,
        session,
        meeting_url=metadata.get("gmeet_link") if isinstance(metadata.get("gmeet_link"), str) else None,
    )
    return session



# A screening HR can mark as a technical failure: it ran to the end, but the
# result can't be trusted (e.g. speech recognition stopped mid-interview).
_TECHNICAL_FAILURE_APPLICATION_STATUSES = frozenset(
    {
        ApplicationStatus.interview_scheduled,
        ApplicationStatus.interview_completed,
        ApplicationStatus.rejected_screening,
    }
)


def mark_technical_failure(
    db: Session,
    *,
    session: InterviewSession,
    actor_id: UUID,
    reason: str,
) -> InterviewSession:
    """HR marks a finished screening as failed for a technical reason.

    The session becomes "failed" (so it can be rescheduled like any failed
    screening) and the reason is kept on it. A candidate rejected on this
    screening is taken out of Rejected: the rejection is reverted on the
    timeline and the application goes back to the screening stage.
    """
    application = session.application
    if application is None:
        application = db.get(Application, session.application_id)
    if application is None:
        raise ValueError("Application not found")

    if session.status != InterviewStatus.completed:
        raise ValueError("Only a completed screening can be marked as a technical failure")
    if application.status not in _TECHNICAL_FAILURE_APPLICATION_STATUSES:
        raise ValueError(
            "The candidate has moved past the screening; it can no longer be marked as failed"
        )

    now = datetime.now(timezone.utc)
    meta = dict(session.interview_metadata) if isinstance(session.interview_metadata, dict) else {}
    meta["technical_failure"] = {
        "reason": reason,
        "marked_by": str(actor_id),
        "marked_at": now.isoformat(),
    }
    session.interview_metadata = meta
    session.status = InterviewStatus.failed
    session.comment = f"Technical issue: {reason}"
    db.add(session)

    from_status = application.status
    if application.status == ApplicationStatus.rejected_screening:
        append_timeline_event(
            db,
            application=application,
            event_type=TimelineEventType.rejection_reverted,
            actor_id=actor_id,
            actor_type=TimelineActorType.user,
            from_status=from_status,
            to_status=ApplicationStatus.interview_scheduled,
            metadata={"reason": reason, "interview_session_id": str(session.id)},
        )
    # Same stage as any failed screening: booked, waiting to be retried.
    application.status = ApplicationStatus.interview_scheduled
    db.add(application)
    append_timeline_event(
        db,
        application=application,
        event_type=TimelineEventType.screening_failed,
        actor_id=actor_id,
        actor_type=TimelineActorType.user,
        from_status=from_status,
        to_status=ApplicationStatus.interview_scheduled,
        metadata={
            "interview_session_id": str(session.id),
            "reason": reason,
            "technical_failure": True,
        },
    )
    db.commit()
    db.refresh(session)
    return session

def cancel_interview_session(
    db: Session,
    *,
    session: InterviewSession,
    actor_id: UUID,
    reason: str | None = None,
    notify_candidate: bool = True,
) -> InterviewSession:
    """HR cancels a booked screening that hasn't started.

    Its bot is taken off the meeting and the Calendar event is deleted. With
    notify_candidate, guests (the candidate included) get Google's
    cancellation email; without it, nobody is emailed. The
    application stays in the screening stage: HR can then book it again or
    reject the candidate (Rejected Low Score, as no screening took place).
    """
    application = session.application
    if application is None:
        application = db.get(Application, session.application_id)
    if application is None:
        raise ValueError("Application not found")

    types = timeline_event_types(db, application.id)
    assert_not_terminal(application, types)
    if session.status == InterviewStatus.in_progress:
        raise ValueError("The screening is underway and can no longer be cancelled")
    if session.status not in {InterviewStatus.scheduled, InterviewStatus.rescheduled}:
        raise ValueError("Only a screening that hasn't started can be cancelled")

    meta = dict(session.interview_metadata) if isinstance(session.interview_metadata, dict) else {}
    bot_id = meta.get("bot_id") if isinstance(meta.get("bot_id"), str) else None
    if bot_id:
        # Otherwise it still joins at the booked time and runs up credits.
        error = abort_screening_session(interview_session_id=session.id, bot_id=bot_id)
        if error:
            raise ValueError(f"Could not remove the screening bot: {error}")
        meta["bot_status"] = "cancelled"

    event_id = meta.get("calendar_event_id")
    if isinstance(event_id, str) and event_id:
        if not cancel_screening_meet(calendar_event_id=event_id, notify=notify_candidate):
            # The bot is gone already, so the screening can't run either way;
            # HR can delete the event by hand.
            logger.warning(
                "Screening cancelled but its Calendar event was not deleted",
                extra={"session_id": str(session.id), "calendar_event_id": event_id},
            )
            meta["calendar_cancel_failed"] = True

    now = datetime.now(timezone.utc)
    meta["cancellation"] = {
        "reason": reason,
        "candidate_notified": notify_candidate,
        "cancelled_by": str(actor_id),
        "cancelled_at": now.isoformat(),
    }
    session.interview_metadata = meta
    session.status = InterviewStatus.cancelled
    # Removing the bot can make Attendee report "fatal_error" and ai-core
    # mark this row "failed" meanwhile; always write the status (see
    # reschedule_interview_session).
    flag_modified(session, "status")
    db.add(session)

    timeline_meta: dict[str, Any] = {
        "interview_session_id": str(session.id),
        "candidate_notified": notify_candidate,
    }
    if reason:
        timeline_meta["reason"] = reason
    append_timeline_event(
        db,
        application=application,
        event_type=TimelineEventType.screening_cancelled,
        actor_id=actor_id,
        actor_type=TimelineActorType.user,
        from_status=application.status,
        to_status=application.status,
        metadata=timeline_meta,
    )
    db.commit()
    db.refresh(session)
    return session


# A booked screening nobody attended (the bot never ran, or nothing reported
# back) is marked "not attended" once its booked end plus this grace period
# has passed, instead of showing "Screening scheduled" forever (Bug-47).
MISSED_SCREENING_GRACE_MINUTES = 30
_DEFAULT_SCREENING_MINUTES = 30


def _booked_minutes(session: InterviewSession) -> int:
    meta = session.interview_metadata if isinstance(session.interview_metadata, dict) else {}
    minutes = meta.get("duration_minutes")
    if isinstance(minutes, (int, float)) and not isinstance(minutes, bool) and minutes > 0:
        return int(minutes)
    return _DEFAULT_SCREENING_MINUTES


def mark_missed_screenings(db: Session, sessions: list[InterviewSession]) -> None:
    """Close screenings left open long after their booked time.

    * Still "scheduled": nobody attended (the bot never ran) -> no-show.
    * Still "in progress": the bot joined but its end was never reported
      (ai-core restarted or was down) -> completed when answers were scored,
      otherwise no-show, the same rule the bot itself uses.
    """
    now = datetime.now(timezone.utc)
    for session in sessions:
        open_statuses = (
            InterviewStatus.scheduled,
            InterviewStatus.rescheduled,
            InterviewStatus.in_progress,
        )
        if session.status not in open_statuses or session.scheduled_at is None:
            continue
        overdue_after = session.scheduled_at + timedelta(
            minutes=_booked_minutes(session) + MISSED_SCREENING_GRACE_MINUTES
        )
        if overdue_after.astimezone(timezone.utc) >= now:
            continue
        new_status = InterviewStatus.no_show
        if session.status == InterviewStatus.in_progress and _scored_answer_count(session) > 0:
            new_status = InterviewStatus.completed
        logger.info(
            "Closing a screening left open after its booked time",
            extra={
                "session_id": str(session.id),
                "from": session.status.value,
                "to": new_status.value,
            },
        )
        update_interview_session_status(db, session=session, new_status=new_status)


def update_interview_session_status(
    db: Session,
    *,
    session: InterviewSession,
    new_status: InterviewStatus,
) -> InterviewSession:
    """Transition a session's status from an internal caller such as a bot webhook.

    Webhooks can arrive out of order and be redelivered, so a session that
    already reached a terminal status is never moved backwards.
    """
    if session.status == new_status:
        return session

    if session.status in _TERMINAL_SESSION_STATUSES:
        return session

    session.status = new_status
    if new_status == InterviewStatus.completed and session.completed_at is None:
        session.completed_at = datetime.now(timezone.utc)

    db.add(session)

    application = session.application
    event_type = _SESSION_STATUS_TIMELINE_EVENTS.get(new_status)
    if application is not None and event_type is not None:
        from_status = application.status
        if (
            new_status == InterviewStatus.completed
            and application.status == ApplicationStatus.interview_scheduled
        ):
            application.status = ApplicationStatus.interview_completed
            db.add(application)

        append_timeline_event(
            db,
            application=application,
            event_type=event_type,
            actor_type=TimelineActorType.system,
            from_status=from_status,
            to_status=application.status,
            metadata={"interview_session_id": str(session.id)},
        )

    db.commit()
    db.refresh(session)
    return session
