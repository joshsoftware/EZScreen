"""Bulk resume upload routes under a job."""

from __future__ import annotations

import asyncio
import queue
from datetime import datetime
from typing import Annotated, AsyncIterator
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse

from src.api.deps import DbSession, require_roles
from src.models.enums import UserRole
from src.models.user import User
from src.schemas.application import (
    ApplicationDetailResponse,
    ApplicationRejectRequest,
    ApplicationResumeResponse,
    ApplicantListItem,
    BulkCreateRequest,
    BulkCreateResponse,
    IngestErrorsResponse,
    JobFitRunResponse,
    SendL1ReportRequest,
    SendL1ReportResponse,
    TimelineEventResponse,
    UploadUrlsRequest,
    UploadUrlsResponse,
)
from src.services import application_service, job_service, l1_report_service
from src.services.application_ingest_progress import (
    encode_sse,
    get_batch_snapshot,
    subscribe,
    unsubscribe,
)
router = APIRouter(
    prefix="/jobs/{job_id}/applications",
    tags=["Candidate Applications"],
)
applicant_router = APIRouter(
    prefix="/jobs/{job_id}/applicants",
    tags=["Candidate Applications"],
)
detail_router = APIRouter(
    prefix="/applications",
    tags=["Candidate Applications"],
)

JobActor = Annotated[
    User,
    Depends(
        require_roles(
            UserRole.hr, UserRole.organization_admin, UserRole.super_admin
        )
    ),
]


def _assert_job_access(user: User, job) -> None:
    if user.role == UserRole.super_admin:
        return
    if user.organization_id != job.organization_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot access another organization",
        )


@router.post(
    "/upload-urls",
    response_model=UploadUrlsResponse,
    summary="Issue pre-signed S3 PUT URLs for resume uploads",
)
def create_upload_urls(
    job_id: UUID,
    body: UploadUrlsRequest,
    db: DbSession,
) -> UploadUrlsResponse:
    job = job_service.get_job(db, job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    try:
        application_service.assert_job_accepts_applications(job)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    try:
        return application_service.create_upload_urls(job, body.files)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to create upload URLs: {exc}",
        ) from exc


@router.post(
    "/bulk",
    response_model=BulkCreateResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Register S3-uploaded resumes and process each independently",
)
def bulk_create_applications(
    job_id: UUID,
    body: BulkCreateRequest,
    db: DbSession,
    current_user: JobActor,
) -> BulkCreateResponse:
    job = job_service.get_job(db, job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    _assert_job_access(current_user, job)
    try:
        return application_service.enqueue_bulk_resumes(
            job, body, actor_id=current_user.id
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc


@router.get(
    "/ingest-errors",
    response_model=IngestErrorsResponse,
    summary="List recent bulk resume ingest failures for this job",
)
def list_ingest_errors(
    job_id: UUID,
    db: DbSession,
    current_user: JobActor,
    since: datetime | None = Query(default=None),
) -> IngestErrorsResponse:
    job = job_service.get_job(db, job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    _assert_job_access(current_user, job)
    return application_service.list_ingest_errors(job_id, since=since)


@router.get(
    "/ingest-stream",
    summary="Stream bulk resume ingest progress for a batch (SSE)",
)
async def stream_ingest_progress(
    job_id: UUID,
    db: DbSession,
    current_user: JobActor,
    batch_id: str = Query(..., min_length=8, max_length=64),
) -> StreamingResponse:
    job = job_service.get_job(db, job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    _assert_job_access(current_user, job)

    subscribed = subscribe(batch_id)
    if subscribed is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ingest batch not found or already expired",
        )
    subscriber, snapshot = subscribed
    if str(snapshot.get("job_id")) != str(job_id):
        unsubscribe(batch_id, subscriber)
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ingest batch not found for this job",
        )

    async def event_generator() -> AsyncIterator[str]:
        try:
            while True:
                try:
                    payload = await asyncio.to_thread(subscriber.get, True, 15.0)
                except queue.Empty:
                    # Keep proxies / browsers from closing idle streams.
                    yield ": keepalive\n\n"
                    latest = get_batch_snapshot(batch_id)
                    if latest and latest.get("done"):
                        yield encode_sse(latest)
                        break
                    continue
                yield encode_sse(payload)
                if payload.get("done"):
                    break
        finally:
            unsubscribe(batch_id, subscriber)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@applicant_router.get(
    "",
    response_model=list[ApplicantListItem],
    summary="List applicants for a job sorted by score",
)
def list_applicants(
    job_id: UUID,
    db: DbSession,
    current_user: JobActor,
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=50),
) -> list[ApplicantListItem]:
    job = job_service.get_job(db, job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    _assert_job_access(current_user, job)
    return application_service.list_applicants(db, job_id=job_id, page=page, limit=limit)


@router.post(
    "/{application_id}/rerun-fit",
    response_model=JobFitRunResponse,
    summary="Recalculate job-fit for an application",
)
def rerun_job_fit(
    job_id: UUID,
    application_id: UUID,
    db: DbSession,
    current_user: JobActor,
) -> JobFitRunResponse:
    job = job_service.get_job(db, job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    _assert_job_access(current_user, job)

    application = application_service.get_application(db, application_id)
    if application is None or application.job_description_id != job_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Application not found",
        )
    try:
        return application_service.rerun_job_fit(db, application=application)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

@applicant_router.post(
    "/{application_id}/re-evaluate",
    response_model=JobFitRunResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Re-parse and re-evaluate an application resume",
)
def re_evaluate_application(
    job_id: UUID,
    application_id: UUID,
    db: DbSession,
    current_user: JobActor,
) -> JobFitRunResponse:
    job = job_service.get_job(db, job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    _assert_job_access(current_user, job)

    application = application_service.get_application(db, application_id)
    if application is None or application.job_description_id != job_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Application not found",
        )
    if application.resume_score is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Application has already been evaluated",
        )
    s3_key = (application.resume_url or "").strip()
    if not isinstance(application.parsed_resume, dict) and not s3_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Application has no resume to re-evaluate",
        )

    application_service.enqueue_candidate_application_pipeline(
        application_id=application.id,
        job_id=job.id,
        s3_key=s3_key,
        reparse_resume=False,
    )
    return JobFitRunResponse(
        application_id=application.id,
        status="queued",
        resume_score=application.resume_score,
    )


@applicant_router.get(
    "/{application_id}/re-evaluation-status",
    summary="Get application re-evaluation status",
)
def get_re_evaluation_status(
    job_id: UUID,
    application_id: UUID,
    db: DbSession,
    current_user: JobActor,
) -> dict[str, str | None]:
    job = job_service.get_job(db, job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    _assert_job_access(current_user, job)
    application = application_service.get_application(db, application_id)
    if application is None or application.job_description_id != job_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Application not found",
        )
    return application_service.get_candidate_application_pipeline_status(application_id)


@detail_router.get(
    "/{application_id}",
    response_model=ApplicationDetailResponse,
    summary="View application details with parsed resume and match data",
)
def get_application(
    application_id: UUID,
    db: DbSession,
    current_user: JobActor,
) -> ApplicationDetailResponse:
    application = application_service.get_application(db, application_id)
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
    return application_service.application_to_detail_response(application)


@detail_router.post(
    "/{application_id}/hr-review",
    response_model=ApplicationDetailResponse,
    summary="Move application into HR review (timeline only; status stays applied)",
)
def move_application_to_hr_review(
    application_id: UUID,
    db: DbSession,
    current_user: JobActor,
) -> ApplicationDetailResponse:
    application = application_service.get_application(db, application_id)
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
        updated = application_service.move_to_hr_review(
            db, application=application, actor_id=current_user.id
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    return application_service.application_to_detail_response(updated)


@detail_router.post(
    "/{application_id}/reject",
    response_model=ApplicationDetailResponse,
    summary="Reject application after fit / during HR review",
)
def reject_application(
    application_id: UUID,
    db: DbSession,
    current_user: JobActor,
    body: ApplicationRejectRequest = ApplicationRejectRequest(),
) -> ApplicationDetailResponse:
    application = application_service.get_application(db, application_id)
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
        updated = application_service.reject_application(
            db,
            application=application,
            actor_id=current_user.id,
            reason=body.reason,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    return application_service.application_to_detail_response(updated)


def _application_for_actor(db, application_id: UUID, current_user: User):
    application = application_service.get_application(db, application_id)
    if application is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Application not found")
    job = application.job_description or job_service.get_job(db, application.job_description_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    _assert_job_access(current_user, job)
    return application


@detail_router.post(
    "/{application_id}/shortlist-l1",
    response_model=ApplicationDetailResponse,
    summary="Select a screened candidate for the L1 interview",
)
def shortlist_application_for_l1(
    application_id: UUID,
    db: DbSession,
    current_user: JobActor,
) -> ApplicationDetailResponse:
    application = _application_for_actor(db, application_id, current_user)
    try:
        updated = application_service.shortlist_for_l1(
            db, application=application, actor_id=current_user.id
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return application_service.application_to_detail_response(updated)


@detail_router.post(
    "/{application_id}/l1-report",
    response_model=SendL1ReportResponse,
    summary="Email the screening report and L1 questions to the L1 panel",
)
def send_l1_report(
    application_id: UUID,
    body: SendL1ReportRequest,
    db: DbSession,
    current_user: JobActor,
) -> SendL1ReportResponse:
    application = _application_for_actor(db, application_id, current_user)
    try:
        recipients = l1_report_service.parse_recipient_emails(body.emails)
        sent = l1_report_service.send_l1_report(
            db,
            application=application,
            actor=current_user,
            recipients=recipients,
            note=body.note,
        )
    except l1_report_service.L1ReportError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except l1_report_service.L1ReportDeliveryError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    count = len(sent["recipients"])
    return SendL1ReportResponse(
        recipients=sent["recipients"],
        cc=sent["cc"],
        message=f"Report sent to {count} {'person' if count == 1 else 'people'}.",
    )


@detail_router.get(
    "/{application_id}/resume",
    response_model=ApplicationResumeResponse,
    summary="Issue pre-signed URLs to preview or download the candidate resume",
)
def get_application_resume(
    application_id: UUID,
    db: DbSession,
    current_user: JobActor,
) -> ApplicationResumeResponse:
    application = application_service.get_application(db, application_id)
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
        return application_service.application_resume_response(application)
    except LookupError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to create resume URLs: {exc}",
        ) from exc


@detail_router.get(
    "/{application_id}/resume/file",
    summary="Stream resume file through the API (preview or download)",
    responses={200: {"content": {"application/pdf": {}}}},
)
def stream_application_resume(
    application_id: UUID,
    db: DbSession,
    current_user: JobActor,
    disposition: str = Query("inline", pattern="^(inline|attachment)$"),
) -> StreamingResponse:
    application = application_service.get_application(db, application_id)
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
        payload = application_service.application_resume_file(application)
    except LookupError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to load resume file: {exc}",
        ) from exc

    file_name = payload["file_name"]
    headers = {
        "Content-Disposition": f'{disposition}; filename="{file_name}"',
        "Cache-Control": "private, no-store",
    }
    if payload.get("content_length") is not None:
        headers["Content-Length"] = str(payload["content_length"])

    return StreamingResponse(
        payload["body"].iter_chunks(),
        media_type=payload["content_type"],
        headers=headers,
    )


@detail_router.get(
    "/{application_id}/timeline",
    response_model=list[TimelineEventResponse],
    summary="List application timeline events in chronological order",
)
def get_application_timeline(
    application_id: UUID,
    db: DbSession,
    current_user: JobActor,
) -> list[TimelineEventResponse]:
    application = application_service.get_application(db, application_id)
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
    return application_service.application_timeline_response(
        db, application_id=application.id
    )
