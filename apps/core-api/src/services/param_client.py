"""HTTP client for the Param.ai Partner API (jobs and applicants).

Docs: https://backend.param.ai/api/docs/ (OpenAPI at /api/schema/).
Requests go to the team subdomain (``PARAM_BASE_URL``, e.g.
https://acme.app.param.ai) with ``Authorization: Token <PARAM_API_TOKEN>``.

Responses are normalized into small dataclasses so the rest of EZScreen does
not depend on Param's field names, which differ between endpoints (``email``
vs ``candidate_email``, experience in months, ...).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import unquote, urlparse

import httpx

from src.config.settings import settings

logger = logging.getLogger(__name__)

# Resumes over this size are refused (matches the HR upload limit).
MAX_RESUME_BYTES = 10 * 1024 * 1024


class ParamError(Exception):
    """Param could not be reached or refused the request."""

    def __init__(self, message: str, *, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class ParamNotConfiguredError(ParamError):
    """PARAM_BASE_URL / PARAM_API_TOKEN are not set."""

    def __init__(self) -> None:
        super().__init__(
            "Param is not connected. Set PARAM_BASE_URL and PARAM_API_TOKEN."
        )


@dataclass
class ParamJob:
    id: str
    title: str
    description: str | None = None
    req_id: str | None = None
    location: str | None = None
    is_remote: bool | None = None
    created_at: datetime | None = None


@dataclass
class ParamJobPage:
    items: list[ParamJob]
    page: int
    total: int | None
    has_next: bool


@dataclass
class ParamApplicant:
    candidate_id: str
    name: str | None = None
    email: str | None = None
    mobile: str | None = None
    experience_years: float | None = None
    applied_at: datetime | None = None
    stage: str | None = None
    has_resume: bool | None = None
    resume_link: str | None = None


@dataclass
class ParamResume:
    content: bytes
    file_name: str
    content_type: str


@dataclass
class _Response:
    status_code: int
    data: Any = field(default=None)


def _parse_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None


def _text(value: object) -> str | None:
    if value is None or isinstance(value, (dict, list)):
        return None
    text = str(value).strip()
    return text or None


def _first(data: dict, *keys: str) -> Any:
    for key in keys:
        value = data.get(key)
        if value not in (None, ""):
            return value
    return None


def _months_to_years(value: object) -> float | None:
    """Param reports experience in months (sometimes as a string)."""
    if value in (None, ""):
        return None
    try:
        months = float(str(value).strip())
    except ValueError:
        return None
    if months < 0:
        return None
    return round(months / 12, 1)


def _location(data: dict) -> str | None:
    text = _text(data.get("location"))
    if text:
        return text
    openings = data.get("location_wise_openings")
    names: list[str] = []
    if isinstance(openings, list):
        for item in openings:
            if isinstance(item, dict):
                name = _text(_first(item, "location", "name", "city"))
            else:
                name = _text(item)
            if name and name not in names:
                names.append(name)
    elif isinstance(openings, dict):
        names = [str(key) for key in openings if str(key).strip()]
    return ", ".join(names[:3]) or None


def normalize_job(data: dict) -> ParamJob | None:
    job_id = _text(data.get("id"))
    if not job_id:
        return None
    return ParamJob(
        id=job_id,
        title=_text(data.get("title")) or "Untitled job",
        description=_text(data.get("description")),
        req_id=_text(data.get("req_id")),
        location=_location(data),
        is_remote=data.get("is_remote") if isinstance(data.get("is_remote"), bool) else None,
        created_at=_parse_datetime(_first(data, "creation_date", "created_at")),
    )


def normalize_applicant(data: dict) -> ParamApplicant | None:
    """One applicant row, from List applications (v1 or v2) or Get application details."""
    candidate = data.get("candidate") if isinstance(data.get("candidate"), dict) else {}
    candidate_id = _text(
        _first(data, "candidate_id", "candidate_uid")
        or _first(candidate, "id", "candidate_id")
        or data.get("id")
    )
    if not candidate_id:
        return None
    source = {**candidate, **data}
    has_resume = source.get("has_resume")
    return ParamApplicant(
        candidate_id=candidate_id,
        name=_text(_first(source, "name", "candidate_name", "full_name")),
        email=_text(_first(source, "email", "candidate_email")),
        mobile=_text(_first(source, "mobile", "phone", "phone_number")),
        experience_years=_months_to_years(source.get("experience")),
        applied_at=_parse_datetime(
            _first(source, "applied_date", "application_created_at", "created_at")
        ),
        stage=_text(_first(source, "stage", "status_category")),
        has_resume=has_resume if isinstance(has_resume, bool) else None,
        resume_link=_text(_first(source, "resume_link", "resume")),
    )


_EXTENSIONS = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
}


def _resume_file_name(url: str, content_type: str, content: bytes, label: str) -> str:
    path_name = unquote(urlparse(url).path.rsplit("/", 1)[-1])
    ext = ""
    match = re.search(r"\.(pdf|docx|doc)$", path_name, re.IGNORECASE)
    if match:
        ext = "." + match.group(1).lower()
    elif content.startswith(b"%PDF"):
        ext = ".pdf"
    elif content.startswith(b"PK"):
        ext = ".docx"
    else:
        ext = _EXTENSIONS.get(content_type, "")
    stem = re.sub(r"[^A-Za-z0-9]+", "_", label).strip("_") or "param_resume"
    return f"{stem}_Resume{ext or '.pdf'}"


class ParamClient:
    def __init__(
        self,
        *,
        base_url: str | None = None,
        token: str | None = None,
        timeout: float | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = (base_url or settings.param_base_url or "").rstrip("/")
        self.token = token or settings.param_api_token
        if not self.base_url or not self.token:
            raise ParamNotConfiguredError()
        self._client = httpx.Client(
            base_url=self.base_url,
            headers={
                "Authorization": f"Token {self.token}",
                "Accept": "application/json",
            },
            timeout=timeout or settings.param_request_timeout_seconds,
            transport=transport,
            follow_redirects=True,
        )

    def __enter__(self) -> "ParamClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    # ---------------------------------------------------------------- HTTP

    def _get(self, path: str, params: dict | None = None, *, allow: set[int] = frozenset()) -> _Response:
        try:
            response = self._client.get(path, params=params)
        except httpx.HTTPError as exc:
            raise ParamError(f"Could not reach Param: {exc}") from exc
        if response.status_code in allow:
            return _Response(response.status_code)
        if response.status_code in (401, 403):
            raise ParamError(
                "Param refused the request. Check that PARAM_API_TOKEN belongs to an "
                "Admin service account.",
                status_code=response.status_code,
            )
        if response.status_code == 404:
            raise ParamError("Not found in Param.", status_code=404)
        if response.is_error:
            logger.warning(
                "Param API error %s on %s: %s",
                response.status_code,
                path,
                response.text[:300],
            )
            raise ParamError(
                f"Param returned an error ({response.status_code}).",
                status_code=response.status_code,
            )
        try:
            return _Response(response.status_code, response.json())
        except ValueError as exc:
            raise ParamError("Param returned a response that is not JSON.") from exc

    # ---------------------------------------------------------------- Jobs

    def list_jobs(self, *, page: int = 1, query: str | None = None, status: str = "active") -> ParamJobPage:
        params: dict[str, Any] = {"page": page, "status": status, "assigned_to": "all"}
        if query:
            params["query"] = query
        data = self._get("/api/sourcing/jobs/", params).data
        if isinstance(data, list):
            rows, total, has_next = data, len(data), False
        elif isinstance(data, dict):
            rows = data.get("results")
            if rows is None and isinstance(data.get("data"), dict):
                rows = data["data"].get("results")
            if rows is None and data.get("id"):
                rows = [data]
            rows = rows if isinstance(rows, list) else []
            total = data.get("total_results") if isinstance(data.get("total_results"), int) else None
            has_next = bool(data.get("next_url") or data.get("next"))
        else:
            rows, total, has_next = [], 0, False
        items = [job for row in rows if isinstance(row, dict) and (job := normalize_job(row))]
        return ParamJobPage(items=items, page=page, total=total, has_next=has_next)

    def get_job(self, job_id: str) -> ParamJob:
        data = self._get(f"/api/sourcing/jobs/{job_id}/").data
        if isinstance(data, dict) and isinstance(data.get("data"), dict):
            data = data["data"]
        job = normalize_job(data) if isinstance(data, dict) else None
        if job is None:
            raise ParamError("Param returned a job without an id.")
        return job

    # ---------------------------------------------------------- Applicants

    def list_applicants(self, job_id: str) -> list[ParamApplicant]:
        """Every applicant on a job.

        Uses "List a job's applicants" (v2), whose rows are documented, and
        falls back to "List all applications" (v1) where v2 is unavailable.
        """
        response = self._get(
            f"/api/sourcing/v2/jobs/{job_id}/applicants/", allow={404, 405}
        )
        if response.data is not None:
            rows = response.data if isinstance(response.data, list) else (
                response.data.get("results") if isinstance(response.data, dict) else None
            )
            return self._normalize_rows(rows)

        applicants: list[ParamApplicant] = []
        seen: set[str] = set()
        for page in range(1, 51):
            data = self._get(f"/api/sourcing/jobs/{job_id}/applicants/", {"page": page}).data
            payload = data.get("data") if isinstance(data, dict) else None
            rows = payload.get("results") if isinstance(payload, dict) else None
            batch = [a for a in self._normalize_rows(rows) if a.candidate_id not in seen]
            if not batch:
                break
            seen.update(a.candidate_id for a in batch)
            applicants.extend(batch)
            if not (isinstance(data, dict) and (data.get("next_url") or data.get("next"))):
                break
        return applicants

    @staticmethod
    def _normalize_rows(rows: object) -> list[ParamApplicant]:
        if not isinstance(rows, list):
            return []
        return [a for row in rows if isinstance(row, dict) and (a := normalize_applicant(row))]

    def get_application(self, *, candidate_id: str, job_id: str) -> ParamApplicant:
        data = self._get(
            "/api/sourcing/mapping_details/",
            {"candidate_uid": candidate_id, "job_uid": job_id},
        ).data
        details = data.get("candidate_details") if isinstance(data, dict) else None
        applicant = normalize_applicant(details) if isinstance(details, dict) else None
        if applicant is None:
            raise ParamError("Param returned an application without candidate details.")
        applicant.candidate_id = candidate_id
        return applicant

    def download_resume(self, url: str, *, label: str) -> ParamResume:
        """Fetch a resume from Param's time-limited signed link."""
        try:
            # Signed storage links carry their own auth; don't send the token there.
            with httpx.Client(timeout=60.0, follow_redirects=True) as client:
                response = client.get(url)
        except httpx.HTTPError as exc:
            raise ParamError(f"Could not download the resume from Param: {exc}") from exc
        if response.is_error:
            raise ParamError(
                f"Could not download the resume from Param ({response.status_code}).",
                status_code=response.status_code,
            )
        content = response.content
        if not content:
            raise ParamError("The resume in Param is empty.")
        if len(content) > MAX_RESUME_BYTES:
            raise ParamError("The resume in Param is larger than 10 MB.")
        content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
        file_name = _resume_file_name(url, content_type, content, label)
        if file_name.endswith(".docx"):
            content_type = _EXTENSIONS_REVERSE[".docx"]
        elif file_name.endswith(".pdf"):
            content_type = "application/pdf"
        elif file_name.endswith(".doc"):
            content_type = "application/msword"
        return ParamResume(content=content, file_name=file_name, content_type=content_type)


_EXTENSIONS_REVERSE = {ext: mime for mime, ext in _EXTENSIONS.items()}
