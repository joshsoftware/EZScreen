"""Interview session routes."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status

from src.api.deps import DbSession, require_roles, verify_internal_service
from src.models.enums import UserRole
from src.models.interview_session import InterviewSession
from src.models.user import User
from src.schemas.interview_analysis import (
    InterviewAnalysisResponse,
    ReEvaluateScreeningRequest,
    SaveEvaluationRequest,
    SaveEvaluationSummaryRequest,
    SaveQaTranscriptRequest,
    SaveTranscriptRequest,
    SuccessMessageResponse,
)
from src.schemas.interview_session import (
    CancelInterviewSessionRequest,
    InterviewSessionResponse,
    MarkTechnicalFailureRequest,
    RescheduleInterviewSessionRequest,
    ScheduleInterviewSessionRequest,
    UpdateInterviewSessionStatusRequest,
)
from src.schemas.recording_import import (
    ClaimedRecordingImport,
    ClaimRecordingImportsRequest,
    ClaimRecordingImportsResponse,
    RecordingImportResultRequest,
    RecordingImportState,
    ScheduleRecordingImportRequest,
)
from src.schemas.candidate_feedback import FeedbackLinkResponse
from src.services import (
    application_service,
    candidate_feedback_service,
    email_service,
    interview_analysis_service,
    job_service,
    interview_session_service,
    recording_import_service,
)

router = APIRouter(
    prefix="/interview-sessions",
    tags=["Interview Sessions & Analysis"],
)

JobActor = Annotated[
    User,
    Depends(
        require_roles(
            UserRole.hr, UserRole.organization_admin, UserRole.super_admin
        )
    ),
]


InternalService = Annotated[None, Depends(verify_internal_service)]


def _get_session_or_404(db: DbSession, session_id: UUID) -> InterviewSession:
    session = interview_session_service.get_interview_session(db, session_id)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Interview session not found",
        )
    return session


def _assert_job_access(user: User, job) -> None:
    if user.role == UserRole.super_admin:
        return
    if user.organization_id != job.organization_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot access another organization",
        )


def _get_session_for_org(
    db: DbSession,
    session_id: UUID,
    current_user: User,
) -> InterviewSession:
    session = interview_session_service.get_interview_session(db, session_id)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Interview session not found",
        )

    application = session.application
    if application is None:
        application = application_service.get_application(db, session.application_id)
    if application is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Application not found",
        )

    job = application.job_description
    if job is None:
        job = job_service.get_job(db, application.job_description_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    _assert_job_access(current_user, job)
    return session


@router.post(
    "",
    response_model=InterviewSessionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Schedule AI screening interview session",
)
def schedule_interview_session(
    body: ScheduleInterviewSessionRequest,
    db: DbSession,
    current_user: JobActor,
) -> InterviewSessionResponse:
    application = application_service.get_application(db, body.application_id)
    if application is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Application not found",
        )

    job = application.job_description
    if job is None:
        job = job_service.get_job(db, application.job_description_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    _assert_job_access(current_user, job)

    try:
        session = interview_session_service.schedule_interview_session(
            db,
            application=application,
            actor_id=current_user.id,
            body=body,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    return interview_session_service.interview_session_to_response(session)


@router.post(
    "/{session_id}/reschedule",
    response_model=InterviewSessionResponse,
    summary="Reschedule an active AI screening session",
)
def reschedule_interview_session(
    session_id: UUID,
    body: RescheduleInterviewSessionRequest,
    db: DbSession,
    current_user: JobActor,
) -> InterviewSessionResponse:
    session = _get_session_for_org(db, session_id, current_user)
    try:
        updated = interview_session_service.reschedule_interview_session(
            db,
            session=session,
            actor_id=current_user.id,
            body=body,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    return interview_session_service.interview_session_to_response(updated)


@router.post(
    "/{session_id}/cancel",
    response_model=InterviewSessionResponse,
    summary="Cancel a booked AI screening that hasn't started",
)
def cancel_interview_session(
    session_id: UUID,
    db: DbSession,
    current_user: JobActor,
    body: CancelInterviewSessionRequest = CancelInterviewSessionRequest(),
) -> InterviewSessionResponse:
    session = _get_session_for_org(db, session_id, current_user)
    try:
        updated = interview_session_service.cancel_interview_session(
            db,
            session=session,
            actor_id=current_user.id,
            reason=body.reason,
            notify_candidate=body.notify_candidate,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    return interview_session_service.interview_session_to_response(updated)


@router.post(
    "/{session_id}/technical-failure",
    response_model=InterviewSessionResponse,
    summary="Mark a completed screening as failed for a technical reason",
)
def mark_technical_failure(
    session_id: UUID,
    body: MarkTechnicalFailureRequest,
    db: DbSession,
    current_user: JobActor,
) -> InterviewSessionResponse:
    session = _get_session_for_org(db, session_id, current_user)
    try:
        updated = interview_session_service.mark_technical_failure(
            db,
            session=session,
            actor_id=current_user.id,
            reason=body.reason,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    return interview_session_service.interview_session_to_response(updated)


@router.post(
    "/{session_id}/qa-transcript",
    response_model=SuccessMessageResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Save technical Q&A transcript for a screening question",
)
def save_qa_transcript(
    session_id: UUID,
    body: SaveQaTranscriptRequest,
    db: DbSession,
    _internal: InternalService,
) -> SuccessMessageResponse:
    session = _get_session_or_404(db, session_id)
    interview_analysis_service.save_qa_transcript(db, session, body)
    return SuccessMessageResponse(message="Transcript saved successfully.")


@router.post(
    "/{session_id}/evaluation",
    response_model=SuccessMessageResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Append per-question screening evaluation",
)
def save_evaluation(
    session_id: UUID,
    body: SaveEvaluationRequest,
    db: DbSession,
    _internal: InternalService,
) -> SuccessMessageResponse:
    session = _get_session_or_404(db, session_id)
    interview_analysis_service.save_evaluation(db, session, body)
    return SuccessMessageResponse(message="Evaluation appended successfully.")


@router.post(
    "/{session_id}/evaluation/summary",
    response_model=SuccessMessageResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Save final screening interview summary",
)
def save_evaluation_summary(
    session_id: UUID,
    body: SaveEvaluationSummaryRequest,
    background_tasks: BackgroundTasks,
    db: DbSession,
    _internal: InternalService,
) -> SuccessMessageResponse:
    session = _get_session_or_404(db, session_id)
    interview_analysis_service.save_evaluation_summary(db, session, body)
    # The meeting chat link is gone once the meeting ends: email it as well.
    email = candidate_feedback_service.claim_feedback_email(db, session)
    if email is not None:
        background_tasks.add_task(email_service.send_candidate_feedback_email, email)
    return SuccessMessageResponse(message="Summary saved successfully.")


@router.post(
    "/{session_id}/feedback-link",
    response_model=FeedbackLinkResponse,
    summary="Link to the candidate feedback form for the current attempt (internal)",
)
def get_feedback_link(
    session_id: UUID,
    db: DbSession,
    _internal: InternalService,
) -> FeedbackLinkResponse:
    session = _get_session_or_404(db, session_id)
    return FeedbackLinkResponse(url=candidate_feedback_service.feedback_url(session))


@router.patch(
    "/{session_id}/status",
    response_model=InterviewSessionResponse,
    summary="Update screening session status from an internal service",
)
def update_interview_session_status(
    session_id: UUID,
    body: UpdateInterviewSessionStatusRequest,
    db: DbSession,
    _internal: InternalService,
) -> InterviewSessionResponse:
    session = _get_session_or_404(db, session_id)
    updated = interview_session_service.update_interview_session_status(
        db,
        session=session,
        new_status=body.status,
    )
    return interview_session_service.interview_session_to_response(updated)


@router.post(
    "/{session_id}/transcript",
    response_model=SuccessMessageResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Save raw conversational transcript metadata",
)
def save_conversation_transcript(
    session_id: UUID,
    body: SaveTranscriptRequest,
    db: DbSession,
    _internal: InternalService,
) -> SuccessMessageResponse:
    session = _get_session_or_404(db, session_id)
    interview_analysis_service.save_conversation_transcript(db, session, body)
    return SuccessMessageResponse(message="Metadata saved successfully.")


@router.post(
    "/recording-imports/claim",
    response_model=ClaimRecordingImportsResponse,
    summary="Claim due meeting-recording copies (internal, ai-core poller)",
)
def claim_recording_imports(
    body: ClaimRecordingImportsRequest,
    db: DbSession,
    _internal: InternalService,
) -> ClaimRecordingImportsResponse:
    claimed = recording_import_service.claim_due_imports(db, limit=body.limit)
    return ClaimRecordingImportsResponse(
        imports=[ClaimedRecordingImport(**item) for item in claimed]
    )


@router.post(
    "/{session_id}/recording-import",
    response_model=RecordingImportState | None,
    summary="Schedule copying the meeting recording into MinIO (internal)",
)
def schedule_recording_import(
    session_id: UUID,
    body: ScheduleRecordingImportRequest,
    db: DbSession,
    _internal: InternalService,
) -> RecordingImportState | None:
    session = _get_session_or_404(db, session_id)
    state = recording_import_service.schedule_import(
        db, session, bot_id=body.bot_id, import_after=body.import_after
    )
    return RecordingImportState(**state) if state else None


@router.post(
    "/{session_id}/recording-import/result",
    response_model=RecordingImportState,
    summary="Report the outcome of a meeting-recording copy (internal)",
)
def report_recording_import_result(
    session_id: UUID,
    body: RecordingImportResultRequest,
    db: DbSession,
    _internal: InternalService,
) -> RecordingImportState:
    session = recording_import_service.get_session_for_import(db, session_id)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Interview session not found",
        )
    try:
        state = recording_import_service.report_result(
            db,
            session,
            success=body.success,
            s3_key=body.s3_key,
            error=body.error,
            retryable=body.retryable,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return RecordingImportState(**state)


@router.get(
    "/{session_id}/analysis",
    response_model=InterviewAnalysisResponse,
    summary="View AI screening analysis report for interview session",
)
def get_interview_analysis(
    session_id: UUID,
    db: DbSession,
    current_user: JobActor,
) -> InterviewAnalysisResponse:
    session = _get_session_for_org(db, session_id, current_user)
    loaded = interview_analysis_service.get_analysis_for_session(db, session.id)
    if loaded is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Interview analysis not found",
        )
    analysis_session, analysis = loaded
    return interview_analysis_service.analysis_to_response(analysis_session, analysis)


@router.post(
    "/{session_id}/analysis/re-evaluate",
    response_model=InterviewAnalysisResponse,
    summary="Re-score a screening's saved answers, optionally after correcting misheard ones",
)
def re_evaluate_interview_analysis(
    session_id: UUID,
    body: ReEvaluateScreeningRequest,
    db: DbSession,
    current_user: JobActor,
) -> InterviewAnalysisResponse:
    session = _get_session_for_org(db, session_id, current_user)
    loaded = interview_analysis_service.get_analysis_for_session(db, session.id)
    if loaded is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Interview analysis not found",
        )
    analysis_session, analysis = loaded
    try:
        actor_name = " ".join(
            part for part in (current_user.first_name, current_user.last_name) if part
        ) or current_user.email
        analysis = interview_analysis_service.re_evaluate_screening(
            db,
            analysis_session,
            analysis,
            body,
            actor_id=current_user.id,
            actor_name=actor_name,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except interview_analysis_service.ScreeningReEvaluationError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    return interview_analysis_service.analysis_to_response(analysis_session, analysis)


@router.get(
    "/{session_id}",
    response_model=InterviewSessionResponse,
    summary="View interview session details",
)
def get_interview_session(
    session_id: UUID,
    db: DbSession,
    current_user: JobActor,
) -> InterviewSessionResponse:
    session = _get_session_for_org(db, session_id, current_user)
    interview_session_service.mark_missed_screenings(db, [session])
    return interview_session_service.interview_session_to_response(session)
