"""HR bulk resume ingest flow."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.config.settings import settings
from src.db.session import SessionLocal
from src.models.application import Application
from src.models.enums import (
    ApplicationSource,
    ApplicationStatus,
    JobStatus,
    TimelineActorType,
    TimelineEventType,
    UserRole,
    UserStatus,
)
from src.models.job_description import JobDescription
from src.models.user import User
from src.schemas.application import (
    BulkCreateRequest,
    BulkCreateResponse,
    IngestErrorItem,
    IngestErrorsResponse,
    UploadFileRequest,
    UploadUrlItem,
    UploadUrlsResponse,
)
from src.services import storage_service
from src.services.application_ai_service import call_parse_resume
from src.services.application_job_fit_service import apply_job_fit
from src.services.application_timeline_service import append_timeline_event
from src.services.candidate_email_masking import mask_email_for_application
from src.services.application_ingest_error_store import (
    clear_ingest_errors,
    list_ingest_errors as list_stored_ingest_errors,
    record_ingest_error,
)
from src.services.application_ingest_progress import (
    mark_item_failure,
    mark_item_parsed,
    mark_item_success,
    start_batch,
)

logger = logging.getLogger(__name__)

# Shared pool — caps concurrent OCR/LLM + DB work across all bulk batches.
_ingest_executor = ThreadPoolExecutor(
    max_workers=max(1, settings.ingest_max_workers),
    thread_name_prefix="resume-ingest",
)

__all__ = [
    "assert_job_accepts_applications",
    "create_upload_urls",
    "enqueue_bulk_resumes",
    "list_ingest_errors",
]


def assert_job_accepts_applications(job: JobDescription) -> None:
    if job.status != JobStatus.published:
        raise ValueError("Job must be published to accept applications")


def create_upload_urls(
    job: JobDescription,
    files: list[UploadFileRequest],
) -> UploadUrlsResponse:
    uploads: list[UploadUrlItem] = []
    for file in files:
        s3_key = storage_service.build_resume_s3_key(
            job.organization_id,
            job.id,
            file.file_name,
        )
        upload_url, expires_at = storage_service.create_presigned_upload_url(
            s3_key,
            file.content_type,
        )
        uploads.append(
            UploadUrlItem(
                file_name=file.file_name,
                s3_key=s3_key,
                upload_url=upload_url,
                expires_at=expires_at,
            )
        )
    return UploadUrlsResponse(uploads=uploads)


def enqueue_bulk_resumes(
    job: JobDescription,
    body: BulkCreateRequest,
    *,
    actor_id: UUID | None = None,
) -> BulkCreateResponse:
    assert_job_accepts_applications(job)

    for resume in body.resumes:
        storage_service.validate_resume_s3_key(
            resume.s3_key,
            organization_id=job.organization_id,
            job_id=job.id,
        )

    # Latest upload attempt only — drop earlier failures so the banner
    # never mixes previous attempts with this one.
    clear_ingest_errors(job.id)

    queued = len(body.resumes)
    batch_id = start_batch(job.id, queued)

    for resume in body.resumes:
        _ingest_executor.submit(
            _process_resume,
            job.id,
            resume.s3_key,
            resume.file_name,
            actor_id,
            batch_id,
        )

    return BulkCreateResponse(job_id=job.id, queued=queued, batch_id=batch_id)


def list_ingest_errors(
    job_id: UUID,
    *,
    since: datetime | None = None,
) -> IngestErrorsResponse:
    raw_items = list_stored_ingest_errors(job_id, since=since)
    errors = [
        IngestErrorItem(
            id=item["id"],
            file_name=item["file_name"],
            error_code=item["error_code"],
            message=item["message"],
            created_at=item["created_at"],
        )
        for item in raw_items
    ]
    return IngestErrorsResponse(errors=errors)


def _process_resume(
    job_id: UUID,
    s3_key: str,
    file_name: str,
    actor_id: UUID | None = None,
    batch_id: str | None = None,
) -> None:
    try:
        ingest_resume(
            job_id,
            s3_key,
            file_name,
            actor_id=actor_id,
            batch_id=batch_id,
        )
    except Exception:
        # Already recorded as an ingest error by ingest_resume.
        pass


def ingest_resume(
    job_id: UUID,
    s3_key: str,
    file_name: str,
    *,
    actor_id: UUID | None = None,
    batch_id: str | None = None,
    known_email: str | None = None,
    known_personal: dict | None = None,
    source: ApplicationSource = ApplicationSource.hr_bulk,
    param_candidate_id: str | None = None,
    record_errors: bool = True,
) -> Application:
    """Parse an uploaded resume, create the candidate + application, score it.

    ``known_email`` / ``known_personal`` come from an ATS record (Param) and
    win over what the resume parser extracted. Failures are recorded as ingest
    errors for the job and re-raised.
    """
    # Parse first without a DB session — OCR/LLM can take minutes and must not
    # hold a pooled connection (that caused QueuePool timeouts on large batches).
    db: Session | None = None
    try:
        parse_payload = call_parse_resume(s3_key=s3_key, file_name=file_name)
        if parse_payload.get("status") != "success":
            raise ValueError(
                parse_payload.get("error_message") or "Resume parsing did not succeed"
            )

        parsed_resume = parse_payload.get("parsed_resume")
        if not isinstance(parsed_resume, dict):
            raise ValueError("Parse response missing parsed_resume")
        logger.info(
            "Resume parse success for job %s, file %s",
            job_id,
            file_name,
        )

        personal = _personal_info(parsed_resume)
        if known_personal:
            personal = {
                **personal,
                **{key: value for key, value in known_personal.items() if value},
            }
        email = _normalize_email(known_email or "") or _extract_email(personal)
        if not email:
            raise ValueError("Could not extract candidate email from parsed resume")

        db = SessionLocal()
        job = db.get(JobDescription, job_id)
        if job is None:
            logger.error("Job %s not found while processing %s", job_id, file_name)
            raise ValueError(f"Job {job_id} not found")

        application_id = uuid4()
        candidate = find_or_create_candidate(
            db,
            email,
            personal,
            application_id=application_id,
        )
        application = _create_application(
            db,
            application_id=application_id,
            job=job,
            candidate=candidate,
            s3_key=s3_key,
            parsed_resume=parsed_resume,
            actor_id=actor_id,
            source=source,
            param_candidate_id=param_candidate_id,
        )
        logger.info(
            "Application created for job %s, file %s, candidate %s, application %s",
            job_id,
            file_name,
            candidate.id,
            application.id,
        )
        db.commit()
        db.refresh(application)
        db.refresh(job)
        if batch_id:
            mark_item_parsed(batch_id, file_name=file_name)

        apply_job_fit(db, job, application, parsed_resume)
        db.commit()
        logger.info(
            "Resume pipeline completed for job %s, file %s, application %s",
            job_id,
            file_name,
            application.id,
        )
        if batch_id:
            mark_item_success(batch_id, file_name=file_name)
        return application
    except Exception as exc:
        error_code, _ = _classify_ingest_error(exc)
        if record_errors or batch_id:
            entry = record_ingest_error(
                job_id,
                file_name=file_name,
                error_code=error_code,
                message=_ingest_error_message(error_code, exc),
            )
            if batch_id:
                mark_item_failure(batch_id, error=entry)
        logger.exception("Failed processing resume %s for job %s", file_name, job_id)
        if db is not None:
            db.rollback()
        raise
    finally:
        if db is not None:
            db.close()


def _classify_ingest_error(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, ValueError):
        text = str(exc).strip()
        lowered = text.lower()
        if "already applied" in lowered:
            return "duplicate_application", text
        if "non-candidate user" in lowered:
            return "invalid_candidate", text
        if "could not extract candidate email" in lowered:
            return "invalid_candidate", text
        if "unsupported resume format" in lowered:
            return "unsupported_format", text
        if "timed out" in lowered or "timeout" in lowered:
            return "parse_timeout", text
        if "pars" in lowered:
            return "parse_failed", text
        return "processing_failed", text or "Resume processing failed"
    return "processing_failed", "Resume processing failed"


def describe_ingest_error(exc: Exception) -> str:
    """HR-facing message for a failed resume import."""
    error_code, _ = _classify_ingest_error(exc)
    return _ingest_error_message(error_code, exc)


def _ingest_error_message(error_code: str, exc: Exception) -> str:
    if error_code == "duplicate_application":
        return "This candidate has already applied to this job."
    if error_code == "invalid_candidate":
        return str(exc).strip() or "Could not create a candidate from this resume."
    if error_code == "unsupported_format":
        if "old word .doc" in str(exc).lower():
            return "This is an old Word .doc file — save it as DOCX or PDF and re-upload."
        return "This file is not a PDF or DOCX resume — upload a PDF or DOCX file."
    if error_code == "parse_timeout":
        return "Resume parsing timed out — re-upload this file."
    if error_code == "parse_failed":
        return str(exc).strip() or "Resume parsing failed."
    if isinstance(exc, ValueError) and str(exc).strip():
        return str(exc).strip()
    return "Resume processing failed."


def find_or_create_candidate(
    db: Session,
    email: str,
    personal: dict,
    *,
    application_id: UUID | None = None,
) -> User:
    normalized = _normalize_email(email)
    if not normalized:
        raise ValueError("Could not extract candidate email from parsed resume")

    if application_id is not None:
        masked = mask_email_for_application(normalized, application_id)
        if masked:
            normalized = masked

    existing = _get_candidate_by_email(db, normalized)
    if existing is not None:
        return _use_existing_candidate(db, existing, personal)

    candidate = User(
        email=normalized,
        role=UserRole.candidate,
        organization_id=None,
        password_hash=None,
        first_name=_string_field(personal, "first_name", max_len=100),
        last_name=_string_field(personal, "last_name", max_len=100),
        phone=_string_field(personal, "phone_number", max_len=50)
        or _string_field(personal, "phone", max_len=50),
        status=UserStatus.active,
    )
    db.add(candidate)
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError:
        # Another worker created this candidate between our lookup and insert.
        db.expunge(candidate)
        existing = _get_candidate_by_email(db, normalized)
        if existing is None:
            raise ValueError(f"Could not resolve candidate for email {normalized}") from None
        return _use_existing_candidate(db, existing, personal)
    return candidate


def _get_candidate_by_email(db: Session, normalized_email: str) -> User | None:
    return db.scalar(select(User).where(func.lower(User.email) == normalized_email))


def _use_existing_candidate(db: Session, existing: User, personal: dict) -> User:
    if existing.role != UserRole.candidate:
        raise ValueError(f"Email {existing.email} belongs to a non-candidate user")
    _fill_candidate_profile(existing, personal)
    db.add(existing)
    db.flush()
    return existing


def _fill_candidate_profile(user: User, personal: dict) -> None:
    first_name = _string_field(personal, "first_name", max_len=100)
    last_name = _string_field(personal, "last_name", max_len=100)
    phone = _string_field(personal, "phone_number", max_len=50) or _string_field(
        personal, "phone", max_len=50
    )
    if first_name and not user.first_name:
        user.first_name = first_name
    if last_name and not user.last_name:
        user.last_name = last_name
    if phone and not user.phone:
        user.phone = phone


def _create_application(
    db: Session,
    *,
    application_id: UUID | None = None,
    job: JobDescription,
    candidate: User,
    s3_key: str,
    parsed_resume: dict,
    actor_id: UUID | None = None,
    source: ApplicationSource = ApplicationSource.hr_bulk,
    param_candidate_id: str | None = None,
) -> Application:
    now = datetime.now(timezone.utc)
    application = Application(
        id=application_id or uuid4(),
        job_description_id=job.id,
        candidate_id=candidate.id,
        resume_url=s3_key,
        parsed_resume=parsed_resume,
        candidate_yoe=_extract_yoe(parsed_resume),
        status=ApplicationStatus.applied,
        source=source,
        param_candidate_id=param_candidate_id,
        applied_at=now,
    )
    db.add(application)
    try:
        db.flush()
    except IntegrityError as exc:
        raise ValueError("Candidate has already applied to this job") from exc

    scored_actor_type = (
        TimelineActorType.user if actor_id is not None else TimelineActorType.system
    )
    append_timeline_event(
        db,
        application=application,
        event_type=TimelineEventType.scored,
        actor_id=actor_id,
        actor_type=scored_actor_type,
        to_status=ApplicationStatus.applied,
    )
    append_timeline_event(
        db,
        application=application,
        event_type=TimelineEventType.resume_parsed,
        actor_type=TimelineActorType.system,
        to_status=ApplicationStatus.applied,
    )
    return application


def _personal_info(parsed_resume: dict) -> dict:
    info = parsed_resume.get("personal_info")
    return info if isinstance(info, dict) else {}


def _string_field(data: dict, key: str, *, max_len: int) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return text[:max_len]


def _extract_email(personal: dict) -> str:
    value = personal.get("email")
    if isinstance(value, str):
        return _normalize_email(value)
    return ""


def _normalize_email(value: str) -> str:
    normalized = value.strip().lower()
    if "@" not in normalized:
        return ""
    return normalized


def _extract_yoe(parsed_resume: dict) -> float | None:
    experience = parsed_resume.get("experience")
    if isinstance(experience, dict):
        total = experience.get("total_years")
        if isinstance(total, (int, float)):
            return float(total)
    relevant = parsed_resume.get("relevant_experience")
    if isinstance(relevant, dict):
        total = relevant.get("total_years")
        if isinstance(total, (int, float)):
            return float(total)
    return None
