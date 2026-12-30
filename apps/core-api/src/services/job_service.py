"""Job description CRUD. Form fields are sent to AI parse/jd; parsed_jd is stored on the job."""

from __future__ import annotations

import copy
import re
from datetime import datetime, timezone
from html import unescape
from uuid import UUID

import httpx
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from src.config.settings import settings
from src.models.enums import JobStatus, UserRole
from src.models.job_description import JobDescription
from src.models.organization import Organization
from src.models.user import User
from src.schemas.job import JobCreate, JobSkills, JobUpdate
from src.services import job_question_service

_JD_PARSE_FIELDS = (
    "title",
    "description",
    "job_type",
    "work_type",
    "location",
    "experience_min",
    "experience_max",
)

__all__ = [
    "list_jobs",
    "get_job",
    "create_job",
    "clone_job",
    "update_job",
    "regenerate_screening_questions",
    "save_screening_questions",
    "resolve_organization_id",
]


def resolve_organization_id(user: User, requested: UUID | None) -> UUID:
    """Return the org to operate on. Super admin must pass organization_id."""
    if user.role == UserRole.super_admin:
        if requested is None:
            raise ValueError("organization_id is required for super_admin")
        return requested
    if user.organization_id is None:
        raise ValueError("User is not bound to an organization")
    if requested is not None and requested != user.organization_id:
        raise PermissionError("Cannot access another organization")
    return user.organization_id


def list_jobs(
    db: Session,
    *,
    organization_id: UUID,
    status: JobStatus | None = None,
    page: int = 1,
    limit: int = 20,
) -> list[JobDescription]:
    stmt = (
        select(JobDescription)
        .where(JobDescription.organization_id == organization_id)
        .options(selectinload(JobDescription.applications))
        # Newest first by the date the list shows ("Posted / created"): a job
        # created long ago but posted today belongs at the top, as on the
        # candidate portal. id breaks ties so pages never overlap.
        .order_by(
            func.coalesce(JobDescription.published_at, JobDescription.created_at).desc(),
            JobDescription.id.desc(),
        )
    )
    if status is not None:
        stmt = stmt.where(JobDescription.status == status)
    offset = max(page - 1, 0) * limit
    stmt = stmt.offset(offset).limit(min(limit, 50))
    return list(db.scalars(stmt).all())


def count_jobs(
    db: Session,
    *,
    organization_id: UUID,
    status: JobStatus | None = None,
) -> int:
    """Total for list_jobs with the same filters, for pagination."""
    stmt = select(func.count(JobDescription.id)).where(
        JobDescription.organization_id == organization_id
    )
    if status is not None:
        stmt = stmt.where(JobDescription.status == status)
    return int(db.scalar(stmt) or 0)


def get_job(db: Session, job_id: UUID) -> JobDescription | None:
    return db.get(JobDescription, job_id)


def _assert_org_active(db: Session, organization_id: UUID) -> None:
    org = db.get(Organization, organization_id)
    if org is None:
        raise LookupError("Organization not found")
    if not org.is_active:
        raise ValueError("Cannot manage jobs for a suspended organization")


def _apply_status_timestamps(job: JobDescription, new_status: JobStatus) -> None:
    now = datetime.now(timezone.utc)
    if new_status == JobStatus.published and job.published_at is None:
        job.published_at = now
        job.closed_at = None
    if new_status == JobStatus.closed:
        job.closed_at = now
    if new_status == JobStatus.draft:
        job.closed_at = None


def _skills_dict(skills: JobSkills | dict | None) -> dict | None:
    if skills is None:
        return None
    if isinstance(skills, JobSkills):
        return skills.model_dump()
    if isinstance(skills, dict):
        return JobSkills.model_validate(skills).model_dump()
    return None


def _skill_name_key(skill: str) -> str:
    return skill.strip().lower()


def _coerce_skill_items(raw: list | None) -> list[dict]:
    if not isinstance(raw, list):
        return []
    items: list[dict] = []
    for entry in raw:
        if isinstance(entry, str):
            name = entry.strip()
            if name:
                items.append({"skill": name, "required_years": None})
        elif isinstance(entry, dict):
            name = entry.get("skill")
            if isinstance(name, str) and name.strip():
                years = entry.get("required_years")
                if years is None:
                    years = entry.get("years")
                items.append({"skill": name.strip(), "required_years": years})
    return items


def _skills_from_parsed_jd(parsed_jd: dict | None) -> dict:
    if not isinstance(parsed_jd, dict):
        return {"must_have": [], "good_to_have": []}
    skills = parsed_jd.get("skills")
    if not isinstance(skills, dict):
        return {"must_have": [], "good_to_have": []}
    return {
        "must_have": _coerce_skill_items(skills.get("must_have")),
        "good_to_have": _coerce_skill_items(skills.get("good_to_have")),
    }


def _parsed_skill_keys(parsed_jd: dict | None) -> set[str]:
    parsed = _skills_from_parsed_jd(parsed_jd)
    keys: set[str] = set()
    for bucket in (parsed.get("must_have"), parsed.get("good_to_have")):
        for item in _coerce_skill_items(bucket):
            keys.add(_skill_name_key(item["skill"]))
    return keys


def _sync_skill_lists(
    current: list[dict],
    new: list[dict],
    *,
    previous_parsed_keys: set[str],
    new_parsed_keys: set[str],
) -> list[dict]:
    result: list[dict] = []
    seen: set[str] = set()
    new_by_key = {
        _skill_name_key(item["skill"]): item
        for item in new
        if _skill_name_key(item["skill"])
    }
    for item in current:
        key = _skill_name_key(item["skill"])
        if not key:
            continue
        if key in previous_parsed_keys and key not in new_parsed_keys:
            continue
        from_new = new_by_key.get(key)
        if from_new is not None and from_new.get("required_years") is not None:
            merged = dict(item)
            merged["required_years"] = from_new["required_years"]
            result.append(merged)
        else:
            result.append(item)
        seen.add(key)
    for item in new:
        key = _skill_name_key(item["skill"])
        if not key or key in seen:
            continue
        result.append(item)
        seen.add(key)
    return result


def _dedupe_prefer_must_have(must_have: list[dict], good_to_have: list[dict]) -> dict:
    """Same skill must not appear in both buckets; must-have wins."""
    must_keys = {
        _skill_name_key(item["skill"])
        for item in must_have
        if _skill_name_key(item["skill"])
    }
    return {
        "must_have": must_have,
        "good_to_have": [
            item
            for item in good_to_have
            if _skill_name_key(item["skill"]) not in must_keys
        ],
    }


def _sync_skills_after_reparse(
    existing: dict | None,
    previous_parsed_jd: dict | None,
    new_parsed_jd: dict | None,
) -> dict:
    """Drop parse-sourced skills removed from JD; keep manual adds; append new parse."""
    base = _skills_dict(existing) or {"must_have": [], "good_to_have": []}
    new_parsed = _skills_from_parsed_jd(new_parsed_jd)
    prev_keys = _parsed_skill_keys(previous_parsed_jd)
    new_keys = _parsed_skill_keys(new_parsed_jd)
    return _dedupe_prefer_must_have(
        _sync_skill_lists(
            _coerce_skill_items(base.get("must_have")),
            _coerce_skill_items(new_parsed.get("must_have")),
            previous_parsed_keys=prev_keys,
            new_parsed_keys=new_keys,
        ),
        _sync_skill_lists(
            _coerce_skill_items(base.get("good_to_have")),
            _coerce_skill_items(new_parsed.get("good_to_have")),
            previous_parsed_keys=prev_keys,
            new_parsed_keys=new_keys,
        ),
    )


_MUST_HAVE_REQUIRED = "Add at least one must-have skill"


def _has_must_have_skill(skills: object) -> bool:
    if not isinstance(skills, dict):
        return False
    must_have = skills.get("must_have")
    return isinstance(must_have, list) and len(must_have) > 0


def _job_has_must_have_skill(job: JobDescription) -> bool:
    if isinstance(job.skills, dict):
        return _has_must_have_skill(job.skills)
    # Older drafts may only carry skills inside parsed_jd.
    parsed = job.parsed_jd if isinstance(job.parsed_jd, dict) else {}
    return _has_must_have_skill(parsed.get("skills"))


def _apply_skills(job: JobDescription, skills: JobSkills | dict | None) -> None:
    payload = _skills_dict(skills)
    job.skills = payload
    parsed = dict(job.parsed_jd) if isinstance(job.parsed_jd, dict) else {}
    if payload is not None:
        parsed["skills"] = payload
        job.parsed_jd = parsed


def _maybe_generate_screening_questions(
    job: JobDescription,
    *,
    previous_status: JobStatus,
    new_status: JobStatus | None,
) -> None:
    """No-op: screening questions are generated per candidate at schedule time."""
    _ = (job, previous_status, new_status)
    return


def _sync_experience_into_parsed_jd(
    parsed_jd: dict | None,
    *,
    experience_min: float | None,
    experience_max: float | None,
) -> dict | None:
    """Prefer form overall experience over LLM rounding when the user set a range."""
    if experience_min is None and experience_max is None:
        return parsed_jd
    parsed = dict(parsed_jd) if isinstance(parsed_jd, dict) else {}
    required = parsed.get("experience_required")
    if not isinstance(required, dict):
        required = {}
    else:
        required = dict(required)
    required["min_years"] = experience_min
    required["max_years"] = experience_max
    parsed["experience_required"] = required
    return parsed


def create_job(
    db: Session,
    *,
    organization_id: UUID,
    created_by: UUID,
    data: JobCreate,
) -> JobDescription:
    _assert_org_active(db, organization_id)
    if data.param_job_id:
        _assert_param_job_free(db, organization_id, data.param_job_id)
    payload = data.model_dump(exclude={"organization_id", "skills"})
    parsed_jd = _sync_experience_into_parsed_jd(
        _call_parse_jd(data),
        experience_min=data.experience_min,
        experience_max=data.experience_max,
    )
    job = JobDescription(
        organization_id=organization_id,
        created_by=created_by,
        parsed_jd=parsed_jd,
        **payload,
    )
    if data.skills is not None:
        _apply_skills(job, data.skills)
    if job.status == JobStatus.published and not _job_has_must_have_skill(job):
        raise ValueError(f"{_MUST_HAVE_REQUIRED} before publishing")
    _apply_status_timestamps(job, job.status)
    _maybe_generate_screening_questions(
        job,
        previous_status=JobStatus.draft,
        new_status=job.status if job.status == JobStatus.published else None,
    )
    db.add(job)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if data.param_job_id:
            raise ValueError(_PARAM_JOB_TAKEN) from exc
        raise
    db.refresh(job)
    return job


_PARAM_JOB_TAKEN = "This Param job has already been imported."


def _assert_param_job_free(db: Session, organization_id: UUID, param_job_id: str) -> None:
    taken = db.scalar(
        select(JobDescription.id).where(
            JobDescription.organization_id == organization_id,
            JobDescription.param_job_id == param_job_id,
        )
    )
    if taken is not None:
        raise ValueError(_PARAM_JOB_TAKEN)


def _clone_root_title(title: str | None) -> str:
    """Strip a trailing `` (Copy)`` / `` (Copy N)`` suffix to get the root title."""
    base = (title or "").strip() or "Untitled job"
    match = re.fullmatch(r"(.*?)(?: \(Copy(?: \d+)?\))?", base)
    root = (match.group(1).strip() if match else base) or "Untitled job"
    return root


def _clone_title(
    db: Session,
    *,
    organization_id: UUID,
    title: str | None,
) -> str:
    """Return the next unique ``{root} (Copy N)`` title within the organization."""
    root = _clone_root_title(title)
    like_root = (
        root.replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )
    stmt = select(JobDescription.title).where(
        JobDescription.organization_id == organization_id,
        JobDescription.title.ilike(f"{like_root} (Copy%", escape="\\"),
    )
    existing = [t for t in db.scalars(stmt).all() if isinstance(t, str)]
    pattern = re.compile(
        rf"^{re.escape(root)} \(Copy(?: (\d+))?\)$",
        re.IGNORECASE,
    )
    used: set[int] = set()
    for existing_title in existing:
        match = pattern.fullmatch(existing_title.strip())
        if not match:
            continue
        used.add(int(match.group(1)) if match.group(1) else 1)
    n = 1
    while n in used:
        n += 1
    return f"{root} (Copy {n})"


def clone_job(
    db: Session,
    source: JobDescription,
    *,
    created_by: UUID,
) -> JobDescription:
    """Duplicate JD fields + skills as a new draft. Does not copy applicants or questions."""
    _assert_org_active(db, source.organization_id)
    cloned = JobDescription(
        organization_id=source.organization_id,
        created_by=created_by,
        title=_clone_title(
            db,
            organization_id=source.organization_id,
            title=source.title,
        ),
        description=source.description,
        job_type=source.job_type,
        work_type=source.work_type,
        location=source.location,
        role_intro=source.role_intro,
        experience_min=source.experience_min,
        experience_max=source.experience_max,
        skills=copy.deepcopy(source.skills) if source.skills is not None else None,
        status=JobStatus.draft,
        parsed_jd=copy.deepcopy(source.parsed_jd) if source.parsed_jd is not None else None,
        screening_questions=None,
        published_at=None,
        closed_at=None,
    )
    db.add(cloned)
    db.commit()
    db.refresh(cloned)
    return cloned


def update_job(db: Session, job: JobDescription, data: JobUpdate) -> JobDescription:
    payload = data.model_dump(exclude_unset=True)
    skills = payload.pop("skills", None)
    skills_set = "skills" in data.model_fields_set
    if skills_set and not _has_must_have_skill(_skills_dict(skills)):
        raise ValueError(_MUST_HAVE_REQUIRED)
    previous_status = job.status
    new_status = payload.get("status")
    if (
        new_status == JobStatus.published
        and previous_status != JobStatus.published
        and not skills_set
        and not _job_has_must_have_skill(job)
    ):
        raise ValueError(f"{_MUST_HAVE_REQUIRED} before publishing")
    for key, value in payload.items():
        setattr(job, key, value)
    if new_status is not None:
        _apply_status_timestamps(job, new_status)
    jd_reparsed = False
    old_parsed_jd = dict(job.parsed_jd) if isinstance(job.parsed_jd, dict) else None
    if any(field in payload for field in _JD_PARSE_FIELDS):
        job.parsed_jd = _sync_experience_into_parsed_jd(
            _call_parse_jd(job),
            experience_min=job.experience_min,
            experience_max=job.experience_max,
        )
        jd_reparsed = True
    if skills_set:
        _apply_skills(job, skills)
    elif jd_reparsed:
        _apply_skills(
            job,
            _sync_skills_after_reparse(job.skills, old_parsed_jd, job.parsed_jd),
        )
    _maybe_generate_screening_questions(
        job,
        previous_status=previous_status,
        new_status=new_status,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


def regenerate_screening_questions(db: Session, job: JobDescription) -> JobDescription:
    if job.status != JobStatus.published:
        raise ValueError("Screening questions can only be generated for published jobs")
    return job_question_service.regenerate_job_screening_questions(db, job)


def save_screening_questions(
    db: Session,
    job: JobDescription,
    questions: list[dict],
) -> JobDescription:
    if job.status != JobStatus.published:
        raise ValueError("Screening questions can only be edited for published jobs")
    return job_question_service.save_job_screening_questions(db, job, questions)


def _enum_value(value: object) -> object:
    return value.value if hasattr(value, "value") else value


def _html_to_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = re.sub(r"(?i)<br\s*/?>", "\n", value)
    text = re.sub(r"(?i)</(p|div|h[1-6]|li)>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip() or None


def _jd_parse_body(source: JobCreate | JobDescription) -> dict:
    return {
        "title": source.title,
        "description": _html_to_text(source.description) or source.description,
        "job_type": _enum_value(source.job_type),
        "work_type": _enum_value(source.work_type),
        "location": source.location,
        "experience_min": source.experience_min,
        "experience_max": source.experience_max,
        "status": _enum_value(source.status),
    }


def _call_parse_jd(source: JobCreate | JobDescription) -> dict:
    url = f"{settings.parsing_service_base_url}/parse/jd"
    try:
        with httpx.Client(timeout=120.0) as client:
            response = client.post(url, json=_jd_parse_body(source))
            response.raise_for_status()
    except httpx.HTTPError as exc:
        raise ValueError(f"JD parsing service unavailable: {exc}") from exc

    data = response.json()
    if not isinstance(data, dict):
        raise ValueError("Invalid response from JD parsing service")
    if data.get("status") != "success":
        raise ValueError(data.get("error_message") or "JD parsing did not succeed")
    parsed_jd = data.get("parsed_jd")
    if not isinstance(parsed_jd, dict):
        raise ValueError("JD parse response missing parsed_jd")
    return parsed_jd
