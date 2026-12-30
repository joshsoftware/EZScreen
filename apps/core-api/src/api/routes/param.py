"""Param.ai import routes (HR / Org Admin / Super Admin)."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from src.api.deps import DbSession, require_roles
from src.config.settings import settings
from src.models.enums import UserRole
from src.models.user import User
from src.schemas.job import JobResponse
from src.schemas.param import (
    ParamApplicantsResponse,
    ParamImportRequest,
    ParamImportResponse,
    ParamJobPrefillResponse,
    ParamJobsResponse,
    ParamSettingsUpdate,
    ParamStatusResponse,
)
from src.services import job_service, param_import_service
from src.services.param_client import ParamError, ParamNotConfiguredError

router = APIRouter(prefix="/integrations/param", tags=["Param.ai"])
job_router = APIRouter(prefix="/jobs/{job_id}/param", tags=["Param.ai"])

ParamActor = Annotated[
    User,
    Depends(
        require_roles(UserRole.hr, UserRole.organization_admin, UserRole.super_admin)
    ),
]


def _param_http_error(exc: ParamError) -> HTTPException:
    if isinstance(exc, ParamNotConfiguredError):
        return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    if exc.status_code == 404:
        return HTTPException(status.HTTP_404_NOT_FOUND, detail=str(exc))
    return HTTPException(status.HTTP_502_BAD_GATEWAY, detail=str(exc))


def _org_id(user: User, requested: UUID | None) -> UUID:
    try:
        return job_service.resolve_organization_id(user, requested)
    except PermissionError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


def _job_for_actor(db, user: User, job_id: UUID):
    job = job_service.get_job(db, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Job not found")
    if user.role != UserRole.super_admin and user.organization_id != job.organization_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Cannot access another organization")
    if not job.param_job_id:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, detail="This job was not imported from Param."
        )
    return job


@router.get("/status", response_model=ParamStatusResponse, summary="Is Param connected?")
def param_status(current_user: ParamActor) -> ParamStatusResponse:
    _ = current_user
    return ParamStatusResponse(
        configured=settings.param_configured,
        auto_sync_enabled=settings.param_auto_sync_enabled,
        sync_interval_minutes=settings.param_sync_interval_minutes,
    )


@router.get("/jobs", response_model=ParamJobsResponse, summary="List active Param jobs")
def list_param_jobs(
    db: DbSession,
    current_user: ParamActor,
    page: int = Query(1, ge=1),
    query: str | None = Query(default=None, max_length=200),
    organization_id: UUID | None = Query(default=None),
) -> ParamJobsResponse:
    org_id = _org_id(current_user, organization_id)
    try:
        return param_import_service.list_param_jobs(
            db, organization_id=org_id, page=page, query=query
        )
    except ParamError as exc:
        raise _param_http_error(exc) from exc


@router.post(
    "/jobs/{param_job_id}/prefill",
    response_model=ParamJobPrefillResponse,
    summary="Prefill the Create Job form from a Param job",
)
def prefill_param_job(
    param_job_id: str,
    db: DbSession,
    current_user: ParamActor,
    organization_id: UUID | None = Query(default=None),
) -> ParamJobPrefillResponse:
    org_id = _org_id(current_user, organization_id)
    try:
        return param_import_service.param_job_prefill(
            db, organization_id=org_id, param_job_id=param_job_id
        )
    except ParamError as exc:
        raise _param_http_error(exc) from exc
    except ValueError as exc:
        detail = str(exc)
        code = (
            status.HTTP_502_BAD_GATEWAY
            if "unavailable" in detail.lower()
            else status.HTTP_400_BAD_REQUEST
        )
        raise HTTPException(code, detail=detail) from exc


@job_router.get(
    "/applicants",
    response_model=ParamApplicantsResponse,
    summary="List this job's Param applicants and whether each is imported",
)
def list_param_applicants(
    job_id: UUID, db: DbSession, current_user: ParamActor
) -> ParamApplicantsResponse:
    job = _job_for_actor(db, current_user, job_id)
    try:
        return param_import_service.param_applicants(db, job)
    except ParamError as exc:
        raise _param_http_error(exc) from exc


@job_router.post(
    "/import",
    response_model=ParamImportResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Import Param applicants (selected, or all not imported yet)",
)
def import_param_applicants(
    job_id: UUID,
    body: ParamImportRequest,
    db: DbSession,
    current_user: ParamActor,
) -> ParamImportResponse:
    job = _job_for_actor(db, current_user, job_id)
    try:
        return param_import_service.import_param_applicants(
            db, job, candidate_ids=body.candidate_ids, actor_id=current_user.id
        )
    except ParamError as exc:
        raise _param_http_error(exc) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@job_router.patch(
    "",
    response_model=JobResponse,
    summary="Turn automatic import of Param applicants on or off",
)
def update_param_settings(
    job_id: UUID,
    body: ParamSettingsUpdate,
    db: DbSession,
    current_user: ParamActor,
) -> JobResponse:
    job = _job_for_actor(db, current_user, job_id)
    job = param_import_service.set_auto_import(db, job, body.auto_import)
    return JobResponse.model_validate(job)
