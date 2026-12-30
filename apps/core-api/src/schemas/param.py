"""Schemas for the Param.ai import endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from src.schemas.job import JdFormPrefill


class ParamStatusResponse(BaseModel):
    configured: bool
    auto_sync_enabled: bool
    sync_interval_minutes: int


class ParamJobItem(BaseModel):
    id: str
    title: str
    req_id: str | None = None
    location: str | None = None
    is_remote: bool | None = None
    created_at: datetime | None = None
    # EZScreen job already created from this Param job.
    imported_job_id: UUID | None = None


class ParamJobsResponse(BaseModel):
    items: list[ParamJobItem]
    page: int
    total: int | None = None
    has_next: bool = False


class ParamJobPrefillResponse(BaseModel):
    param_job_id: str
    title: str
    form: JdFormPrefill
    imported_job_id: UUID | None = None


class ParamSyncInfo(BaseModel):
    auto_import: bool
    last_synced_at: datetime | None = None
    last_error: str | None = None
    last_imported: int | None = None


ParamApplicantStatus = Literal["new", "imported", "importing", "failed", "no_resume"]


class ParamApplicantItem(BaseModel):
    candidate_id: str
    name: str | None = None
    email: str | None = None
    experience_years: float | None = None
    applied_at: datetime | None = None
    stage: str | None = None
    status: ParamApplicantStatus
    application_id: UUID | None = None
    error: str | None = None


class ParamApplicantsResponse(BaseModel):
    param_job_id: str
    sync: ParamSyncInfo
    accepts_applications: bool
    applicants: list[ParamApplicantItem]


class ParamImportRequest(BaseModel):
    # None imports every applicant not imported yet.
    candidate_ids: list[str] | None = Field(default=None, max_length=500)


class ParamImportResponse(BaseModel):
    queued: int
    skipped: int
    batch_id: str | None = None


class ParamSettingsUpdate(BaseModel):
    auto_import: bool
