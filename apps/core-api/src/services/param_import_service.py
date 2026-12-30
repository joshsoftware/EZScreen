"""Import jobs and applicants from Param.ai into EZScreen.

Jobs: HR picks a Param job; its description is turned into a prefilled Create
Job form (same AI prefill as an uploaded JD file) and saved with
``param_job_id``.

Applicants: for a job imported from Param, each Param applicant's resume is
downloaded, stored like an HR upload and run through the normal resume
pipeline (parse, candidate profile, application, job-fit score). Applicants
are imported by HR (pick some, or all new) and automatically on a timer
(see param_sync_scheduler). Each Param applicant is imported into a job once.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.config.settings import settings
from src.db.session import SessionLocal
from src.models.application import Application
from src.models.enums import ApplicationSource, JobStatus
from src.models.job_description import JobDescription
from src.models.user import User
from src.schemas.param import (
    ParamApplicantItem,
    ParamApplicantsResponse,
    ParamImportResponse,
    ParamJobItem,
    ParamJobPrefillResponse,
    ParamJobsResponse,
    ParamSyncInfo,
)
from src.services import storage_service
from src.services.application_ingest_error_store import record_ingest_error
from src.services.application_ingest_progress import mark_item_failure, start_batch
from src.services.application_ingest_service import (
    _ingest_executor,
    describe_ingest_error,
    ingest_resume,
)
from src.services.candidate_email_masking import mask_email_for_application
from src.services.job_import_service import import_jd_file
from src.services.job_service import _html_to_text
from src.services.param_client import ParamApplicant, ParamClient, ParamError

logger = logging.getLogger(__name__)

# Applicants queued or being imported in this process: (job_id, candidate_id).
_IN_FLIGHT: set[tuple[UUID, str]] = set()
_IN_FLIGHT_LOCK = threading.Lock()

STATUS_NEW = "new"
STATUS_IMPORTED = "imported"
STATUS_IMPORTING = "importing"
STATUS_FAILED = "failed"
STATUS_NO_RESUME = "no_resume"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _client() -> ParamClient:
    return ParamClient()


# ───────────────────────────────────────────────────────────────── Jobs


def _imported_jobs(db: Session, organization_id: UUID, param_job_ids: list[str]) -> dict[str, UUID]:
    if not param_job_ids:
        return {}
    rows = db.execute(
        select(JobDescription.param_job_id, JobDescription.id).where(
            JobDescription.organization_id == organization_id,
            JobDescription.param_job_id.in_(param_job_ids),
        )
    ).all()
    return {param_id: job_id for param_id, job_id in rows}


def list_param_jobs(
    db: Session,
    *,
    organization_id: UUID,
    page: int = 1,
    query: str | None = None,
) -> ParamJobsResponse:
    with _client() as client:
        result = client.list_jobs(page=page, query=(query or "").strip() or None)
    imported = _imported_jobs(db, organization_id, [job.id for job in result.items])
    return ParamJobsResponse(
        items=[
            ParamJobItem(
                id=job.id,
                title=job.title,
                req_id=job.req_id,
                location=job.location,
                is_remote=job.is_remote,
                created_at=job.created_at,
                imported_job_id=imported.get(job.id),
            )
            for job in result.items
        ],
        page=result.page,
        total=result.total,
        has_next=result.has_next,
    )


def param_job_prefill(
    db: Session,
    *,
    organization_id: UUID,
    param_job_id: str,
) -> ParamJobPrefillResponse:
    """Turn a Param job into Create Job form values (nothing is saved yet)."""
    existing = _imported_jobs(db, organization_id, [param_job_id]).get(param_job_id)
    with _client() as client:
        job = client.get_job(param_job_id)
    text = _html_to_text(job.description) or (job.description or "").strip()
    if not text:
        raise ValueError("This Param job has no description to import.")
    content = f"{job.title}\n\n{text}"
    if job.location:
        content = f"{job.title}\nLocation: {job.location}\n\n{text}"
    prefill = import_jd_file(
        file_name="param-job.txt",
        content=content.encode("utf-8"),
        content_type="text/plain",
    )
    form = prefill.form
    # Param's title is the one HR knows the job by.
    form.title = job.title or form.title
    if job.location and not form.location:
        form.location = job.location
    return ParamJobPrefillResponse(
        param_job_id=job.id,
        title=job.title,
        form=form,
        imported_job_id=existing,
    )


# ─────────────────────────────────────────────────────────── Applicants


def _sync_state(job: JobDescription) -> dict[str, Any]:
    return dict(job.param_sync or {})


def sync_info(job: JobDescription) -> ParamSyncInfo:
    state = _sync_state(job)
    return ParamSyncInfo(
        auto_import=job.param_auto_import,
        last_synced_at=state.get("last_synced_at"),
        last_error=state.get("last_error"),
        last_imported=state.get("last_imported"),
    )


def _lookup_email(email: str | None) -> str | None:
    """The address an imported candidate would be stored under (dev masks it)."""
    normalized = (email or "").strip().lower()
    if "@" not in normalized:
        return None
    return mask_email_for_application(normalized) or normalized


def _existing_applications(
    db: Session, job: JobDescription, applicants: list[ParamApplicant]
) -> tuple[dict[str, Application], dict[str, Application]]:
    """Applications on this job matched by Param id, and by candidate email."""
    by_param: dict[str, Application] = {}
    by_email: dict[str, Application] = {}
    rows = db.execute(
        select(Application, func.lower(User.email))
        .join(User, User.id == Application.candidate_id)
        .where(Application.job_description_id == job.id)
    ).all()
    for application, email in rows:
        if application.param_candidate_id:
            by_param[application.param_candidate_id] = application
        if email:
            by_email[email] = application
    wanted = {_lookup_email(a.email) for a in applicants} - {None}
    return by_param, {email: app for email, app in by_email.items() if email in wanted}


def _in_flight(job_id: UUID, candidate_id: str) -> bool:
    with _IN_FLIGHT_LOCK:
        return (job_id, candidate_id) in _IN_FLIGHT


def _classify(
    db: Session, job: JobDescription, applicants: list[ParamApplicant]
) -> list[tuple[ParamApplicant, str, Application | None, dict | None]]:
    """(applicant, status, existing application, failure record) per applicant.

    An applicant already on the job under the same email (e.g. uploaded by HR
    before the job was linked to Param) is linked to its Param id here, so it
    is shown as imported and never imported twice.
    """
    by_param, by_email = _existing_applications(db, job, applicants)
    failures = _sync_state(job).get("failures") or {}
    linked = False
    out = []
    for applicant in applicants:
        existing = by_param.get(applicant.candidate_id)
        if existing is None:
            email_match = by_email.get(_lookup_email(applicant.email) or "")
            if email_match is not None and email_match.param_candidate_id is None:
                email_match.param_candidate_id = applicant.candidate_id
                by_param[applicant.candidate_id] = email_match
                existing = email_match
                linked = True
            elif email_match is not None:
                existing = email_match
        failure = failures.get(applicant.candidate_id)
        if existing is not None:
            status = STATUS_IMPORTED
        elif _in_flight(job.id, applicant.candidate_id):
            status = STATUS_IMPORTING
        elif applicant.has_resume is False:
            status = STATUS_NO_RESUME
        elif failure:
            status = STATUS_FAILED
        else:
            status = STATUS_NEW
        out.append((applicant, status, existing, failure))
    if linked:
        db.commit()
    return out


def require_param_job(job: JobDescription) -> str:
    if not job.param_job_id:
        raise ValueError("This job was not imported from Param.")
    return job.param_job_id


def param_applicants(db: Session, job: JobDescription) -> ParamApplicantsResponse:
    param_job_id = require_param_job(job)
    with _client() as client:
        applicants = client.list_applicants(param_job_id)
    rows = _classify(db, job, applicants)
    return ParamApplicantsResponse(
        param_job_id=param_job_id,
        sync=sync_info(job),
        accepts_applications=job.status == JobStatus.published,
        applicants=[
            ParamApplicantItem(
                candidate_id=applicant.candidate_id,
                name=applicant.name,
                email=applicant.email,
                experience_years=applicant.experience_years,
                applied_at=applicant.applied_at,
                stage=applicant.stage,
                status=status,
                application_id=existing.id if existing is not None else None,
                error=(failure or {}).get("message") if status == STATUS_FAILED else None,
            )
            for applicant, status, existing, failure in rows
        ],
    )


def _applicant_label(applicant: ParamApplicant) -> str:
    return applicant.name or applicant.email or f"Param applicant {applicant.candidate_id[:8]}"


def _split_name(name: str | None) -> tuple[str | None, str | None]:
    parts = (name or "").split()
    if not parts:
        return None, None
    return parts[0][:100], (" ".join(parts[1:])[:100] or None)


def import_param_applicants(
    db: Session,
    job: JobDescription,
    *,
    candidate_ids: list[str] | None,
    actor_id: UUID | None,
    automatic: bool = False,
) -> ParamImportResponse:
    """Queue Param applicants for import.

    ``candidate_ids`` None means every applicant not imported yet. Applicants
    without a resume in Param are skipped. The automatic run also skips ones
    that already failed ``PARAM_MAX_AUTO_ATTEMPTS`` times; HR importing by
    hand retries them.
    """
    param_job_id = require_param_job(job)
    if job.status != JobStatus.published:
        raise ValueError("Publish the job before importing applicants.")
    with _client() as client:
        applicants = client.list_applicants(param_job_id)
    rows = _classify(db, job, applicants)
    wanted = set(candidate_ids) if candidate_ids is not None else None

    to_queue: list[ParamApplicant] = []
    skipped = 0
    for applicant, status, _existing, failure in rows:
        if wanted is not None and applicant.candidate_id not in wanted:
            continue
        if status in (STATUS_IMPORTED, STATUS_IMPORTING):
            skipped += 1
            continue
        if status == STATUS_NO_RESUME:
            # Nothing to score; it would only fail.
            skipped += 1
            continue
        if (
            automatic
            and status == STATUS_FAILED
            and int((failure or {}).get("attempts") or 0) >= settings.param_max_auto_attempts
        ):
            continue
        to_queue.append(applicant)

    queued: list[ParamApplicant] = []
    with _IN_FLIGHT_LOCK:
        for applicant in to_queue:
            key = (job.id, applicant.candidate_id)
            if key not in _IN_FLIGHT:
                _IN_FLIGHT.add(key)
                queued.append(applicant)
    skipped += len(to_queue) - len(queued)

    batch_id = start_batch(job.id, len(queued)) if queued and not automatic else None
    for applicant in queued:
        _ingest_executor.submit(
            _import_applicant,
            job.id,
            param_job_id,
            applicant,
            actor_id,
            batch_id,
            automatic,
        )
    if queued:
        logger.info(
            "Queued %s Param applicant(s) for job %s (%s)",
            len(queued),
            job.id,
            "automatic" if automatic else "manual",
        )
    return ParamImportResponse(queued=len(queued), skipped=skipped, batch_id=batch_id)


def _update_sync_state(job_id: UUID, update) -> None:
    """Apply ``update(state)`` to a job's param_sync under a row lock."""
    db = SessionLocal()
    try:
        job = db.execute(
            select(JobDescription).where(JobDescription.id == job_id).with_for_update()
        ).scalar_one_or_none()
        if job is None:
            return
        state = _sync_state(job)
        state["failures"] = dict(state.get("failures") or {})
        update(state)
        job.param_sync = state
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Could not update Param sync state for job %s", job_id)
    finally:
        db.close()


def _record_failure(job_id: UUID, candidate_id: str, message: str) -> None:
    def update(state: dict) -> None:
        previous = state["failures"].get(candidate_id) or {}
        state["failures"][candidate_id] = {
            "attempts": int(previous.get("attempts") or 0) + 1,
            "message": message[:500],
            "at": _utcnow().isoformat(),
        }

    _update_sync_state(job_id, update)


def _clear_failure(job_id: UUID, candidate_id: str) -> None:
    def update(state: dict) -> None:
        state["failures"].pop(candidate_id, None)

    _update_sync_state(job_id, update)


def _import_applicant(
    job_id: UUID,
    param_job_id: str,
    hint: ParamApplicant,
    actor_id: UUID | None,
    batch_id: str | None,
    automatic: bool,
) -> None:
    label = _applicant_label(hint)
    try:
        try:
            with _client() as client:
                details = client.get_application(
                    candidate_id=hint.candidate_id, job_id=param_job_id
                )
                for attr in ("name", "email", "mobile", "experience_years"):
                    if getattr(details, attr) is None:
                        setattr(details, attr, getattr(hint, attr))
                label = _applicant_label(details)
                if not details.resume_link:
                    raise ParamError("This applicant has no resume in Param.")
                resume = client.download_resume(details.resume_link, label=label)

            db = SessionLocal()
            try:
                job = db.get(JobDescription, job_id)
                if job is None:
                    raise ValueError("Job not found")
                organization_id = job.organization_id
            finally:
                db.close()
            s3_key = storage_service.build_resume_s3_key(
                organization_id, job_id, resume.file_name
            )
            storage_service.put_resume_object(s3_key, resume.content, resume.content_type)
        except Exception as exc:
            # Failed before the resume pipeline, which records its own errors.
            message = str(exc) if isinstance(exc, (ParamError, ValueError)) else (
                "Could not fetch this applicant from Param."
            )
            if not automatic or batch_id:
                entry = record_ingest_error(
                    job_id, file_name=label, error_code="param_import_failed", message=message
                )
                if batch_id:
                    mark_item_failure(batch_id, error=entry)
            logger.warning(
                "Param applicant %s for job %s could not be fetched: %s",
                hint.candidate_id,
                job_id,
                exc,
            )
            _record_failure(job_id, hint.candidate_id, message)
            return

        first_name, last_name = _split_name(details.name)
        try:
            ingest_resume(
                job_id,
                s3_key,
                resume.file_name,
                actor_id=actor_id,
                batch_id=batch_id,
                known_email=details.email,
                known_personal={
                    "first_name": first_name,
                    "last_name": last_name,
                    "phone": details.mobile,
                },
                source=ApplicationSource.param,
                param_candidate_id=hint.candidate_id,
                record_errors=not automatic,
            )
        except Exception as exc:
            message = describe_ingest_error(exc)
            if "already applied" in message.lower():
                # Same person already on the job (another import won the race).
                _clear_failure(job_id, hint.candidate_id)
                return
            _record_failure(job_id, hint.candidate_id, message)
            return
        _clear_failure(job_id, hint.candidate_id)
    finally:
        with _IN_FLIGHT_LOCK:
            _IN_FLIGHT.discard((job_id, hint.candidate_id))


def set_auto_import(db: Session, job: JobDescription, enabled: bool) -> JobDescription:
    require_param_job(job)
    job.param_auto_import = enabled
    db.commit()
    db.refresh(job)
    return job


# ─────────────────────────────────────────────────────────── Auto sync


def sync_job(db: Session, job: JobDescription) -> int:
    """Automatic run for one job: queue every new Param applicant."""
    try:
        result = import_param_applicants(
            db, job, candidate_ids=None, actor_id=None, automatic=True
        )
    except (ParamError, ValueError) as exc:
        error = str(exc)
        queued = 0
    else:
        error = None
        queued = result.queued

    def update(state: dict) -> None:
        state["last_synced_at"] = _utcnow().isoformat()
        state["last_error"] = error
        state["last_imported"] = queued

    _update_sync_state(job.id, update)
    return queued


def jobs_to_sync(db: Session) -> list[JobDescription]:
    return list(
        db.scalars(
            select(JobDescription).where(
                JobDescription.param_job_id.is_not(None),
                JobDescription.param_auto_import.is_(True),
                JobDescription.status == JobStatus.published,
            )
        )
    )
