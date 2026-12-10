"""Email a candidate's screening report and L1 questions to the L1 panel.

HR selects a screened candidate for L1, then sends the panel (any number of
comma-separated addresses) one email with: the candidate, the screening score
and AI summary, how each screening answer scored, and the deeper L1 / L2
questions generated for this candidate alongside the screening questions.

Sent from the app's mail account (EMAIL_FROM), with the HR user in Cc and as
Reply-To so the panel's replies reach them. Each send is kept on the
application timeline.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.config.settings import settings
from src.models.application import Application
from src.models.enums import (
    ApplicationStatus,
    InterviewStatus,
    TimelineActorType,
    TimelineEventType,
)
from src.models.interview_session import InterviewSession
from src.models.user import User
from src.services import email_service
from src.services.application_timeline_service import append_timeline_event

__all__ = [
    "L1ReportDeliveryError",
    "L1ReportError",
    "MAX_L1_RECIPIENTS",
    "parse_recipient_emails",
    "send_l1_report",
]

MAX_L1_RECIPIENTS = 20
_EMAIL_RE = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")

_CATEGORY_LABELS = {
    "must_have_matched": "Must-have",
    "must_have": "Must-have",
    "good_to_have": "Good to have",
    "experience_domain": "Role & domain",
    "lacking_skill": "Skill gaps",
}
_DEPTH_LABELS = {
    "aware": "Awareness",
    "partial_depth": "Partial depth",
    "full_depth": "Full depth",
}


class L1ReportError(ValueError):
    """The report can't be sent (wrong stage, no screening, bad emails, ...)."""


class L1ReportDeliveryError(RuntimeError):
    """The mail provider refused or failed to send the report."""


def parse_recipient_emails(raw: str | list[str]) -> list[str]:
    """Split "a@x.com, b@y.com" (commas, semicolons or new lines) into addresses."""
    parts = raw if isinstance(raw, list) else re.split(r"[,;\n]", raw or "")
    emails: list[str] = []
    invalid: list[str] = []
    for part in parts:
        email = str(part).strip().strip("<>").strip().lower()
        if not email:
            continue
        if _EMAIL_RE.match(email):
            emails.append(email)
        else:
            invalid.append(str(part).strip())
    if invalid:
        raise L1ReportError(f"Not a valid email address: {', '.join(invalid)}")
    emails = list(dict.fromkeys(emails))
    if not emails:
        raise L1ReportError("Enter at least one email address")
    if len(emails) > MAX_L1_RECIPIENTS:
        raise L1ReportError(f"Send to at most {MAX_L1_RECIPIENTS} people at once")
    return emails


def _latest_completed_screening(db: Session, application_id: UUID) -> InterviewSession | None:
    return db.scalars(
        select(InterviewSession)
        .where(
            InterviewSession.application_id == application_id,
            InterviewSession.status == InterviewStatus.completed,
        )
        .order_by(InterviewSession.created_at.desc())
        .limit(1)
    ).first()


def _as_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number


def _decision_label(score: float | None, answered: int) -> str:
    if score is None:
        return "Not scored"
    if answered == 0:
        return "No answers scored"
    if score >= 7:
        return "Strong fit"
    if score >= 5:
        return "Borderline"
    return "Not a strong fit"


def _summary_points(text: Any) -> list[str]:
    if not isinstance(text, str):
        return []
    points = [line.strip().lstrip("•-* ").strip() for line in text.splitlines()]
    return [point for point in points if point]


def _l1_questions(generated: Any) -> list[dict[str, Any]]:
    if not isinstance(generated, dict) or not isinstance(generated.get("l1_l2"), list):
        return []
    return [q for q in generated["l1_l2"] if isinstance(q, dict) and q.get("question")]


@dataclass
class _Answer:
    question: str
    category: str
    score: float | None
    feedback: str


@dataclass
class _Report:
    candidate_name: str
    candidate_email: str | None
    candidate_phone: str | None
    candidate_yoe: float | None
    job_title: str
    organization_name: str | None
    overall_score: float | None
    decision: str
    answered: int
    planned: int
    summary_points: list[str]
    category_scores: list[tuple[str, float, int]]
    answers: list[_Answer]
    l1_questions: list[dict[str, Any]]
    profile_url: str
    hr_name: str
    note: str | None = None


def _build_report(
    application: Application, session: InterviewSession, actor: User, note: str | None
) -> _Report:
    candidate = application.candidate
    job = application.job_description
    analysis = session.analysis
    result = analysis.analysis_result if analysis and isinstance(analysis.analysis_result, dict) else {}
    summary = result.get("final_summary") if isinstance(result.get("final_summary"), dict) else {}
    evaluations = [e for e in result.get("evaluations") or [] if isinstance(e, dict)]

    answers = [
        _Answer(
            question=str(e.get("question") or "").strip(),
            category=_CATEGORY_LABELS.get(str(e.get("category")), "Other"),
            score=_as_float(e.get("score")),
            feedback=str(e.get("feedback") or "").strip(),
        )
        for e in evaluations
        if e.get("question")
    ]
    by_category: dict[str, list[float]] = {}
    for answer in answers:
        if answer.score is not None:
            by_category.setdefault(answer.category, []).append(answer.score)
    category_scores = [
        (label, sum(scores) / len(scores), len(scores)) for label, scores in by_category.items()
    ]

    generated = session.generated_questions
    screening_planned = (
        generated.get("screening") if isinstance(generated, dict) else generated
    )
    overall = _as_float(summary.get("overall_score"))
    name = " ".join(filter(None, [candidate.first_name, candidate.last_name])) if candidate else ""
    hr_name = " ".join(filter(None, [actor.first_name, actor.last_name])) or actor.email
    base = settings.frontend_base_url.rstrip("/")
    return _Report(
        candidate_name=name or (candidate.email if candidate else "The candidate"),
        candidate_email=candidate.email if candidate else None,
        candidate_phone=candidate.phone if candidate else None,
        candidate_yoe=application.candidate_yoe,
        job_title=(job.title if job else None) or "the role",
        organization_name=job.organization.name if job and job.organization else None,
        overall_score=overall,
        decision=_decision_label(overall, len(answers)),
        answered=len(answers),
        planned=len(screening_planned) if isinstance(screening_planned, list) else 0,
        summary_points=_summary_points(summary.get("final_recommendation")),
        category_scores=category_scores,
        answers=answers,
        l1_questions=_l1_questions(generated),
        profile_url=f"{base}/org-admin/jobs/{application.job_description_id}/applicants/{application.id}",
        hr_name=hr_name,
        note=note.strip() if note and note.strip() else None,
    )


def _fmt(score: float | None) -> str:
    return "—" if score is None else f"{score:.1f}"


def _report_text(r: _Report) -> str:
    lines = [
        "Hi,",
        "",
        f"{r.candidate_name} has been selected for the L1 interview for {r.job_title}. "
        "Below is the candidate's AI screening report and the L1 questions prepared "
        "for the candidate.",
    ]
    if r.note:
        lines += ["", f"Note from {r.hr_name}: {r.note}"]
    lines += [
        "",
        "CANDIDATE",
        f"Name: {r.candidate_name}",
        f"Email: {r.candidate_email or '—'}",
        f"Phone: {r.candidate_phone or '—'}",
        f"Experience: {'—' if r.candidate_yoe is None else f'{r.candidate_yoe:g} years'}",
        "",
        "SCREENING RESULT",
        f"Overall score: {_fmt(r.overall_score)} / 10 · {r.decision}",
        f"Questions answered: {r.answered}" + (f" of {r.planned} planned" if r.planned else ""),
    ]
    if r.category_scores:
        lines.append("By category (average per answer, out of 10):")
        lines += [f"  - {label}: {avg:.1f} ({count} answered)" for label, avg, count in r.category_scores]
    if r.summary_points:
        lines += ["", "AI SUMMARY"] + [f"- {point}" for point in r.summary_points]
    if r.answers:
        lines += ["", "SCREENING ANSWERS"]
        for i, a in enumerate(r.answers, 1):
            lines.append(f"{i}. [{a.category}] {a.question} — {_fmt(a.score)}/10")
            if a.feedback:
                lines.append(f"   {a.feedback}")
    lines += ["", f"L1 QUESTIONS ({len(r.l1_questions)})"]
    if r.l1_questions:
        for i, q in enumerate(r.l1_questions, 1):
            focus = " · ".join(
                filter(None, [q.get("skill_focus"), _DEPTH_LABELS.get(str(q.get("answer_depth")))])
            )
            lines.append(f"{i}. {q['question']}" + (f" ({focus})" if focus else ""))
            keywords = q.get("expected_keywords")
            if isinstance(keywords, list) and keywords:
                lines.append(f"   Look for: {', '.join(str(k) for k in keywords)}")
    else:
        lines.append("No L1 questions were generated for this candidate.")
    lines += [
        "",
        f"Full analysis, transcript and recording (EZScreen login needed): {r.profile_url}",
        "",
        "Regards,",
        r.hr_name,
    ]
    return "\n".join(lines)


def _e(value: Any) -> str:
    return html.escape(str(value))


def _score_color(score: float | None) -> str:
    if score is None:
        return "#6b7c8f"
    if score >= 7:
        return "#065F46"
    if score >= 5:
        return "#92400E"
    return "#ba1a1a"


def _report_html(r: _Report) -> str:
    def section(title: str, body: str) -> str:
        return (
            '<tr><td style="padding:20px 28px 0;">'
            f'<p style="margin:0 0 10px;font-size:12px;font-weight:bold;letter-spacing:.06em;'
            f'text-transform:uppercase;color:#2b7fd4;">{_e(title)}</p>{body}</td></tr>'
        )

    details = "".join(
        f'<tr><td style="padding:3px 0;color:#6b7c8f;width:110px;">{_e(k)}</td>'
        f'<td style="padding:3px 0;">{_e(v)}</td></tr>'
        for k, v in [
            ("Email", r.candidate_email or "—"),
            ("Phone", r.candidate_phone or "—"),
            ("Experience", "—" if r.candidate_yoe is None else f"{r.candidate_yoe:g} years"),
            ("Role", r.job_title),
        ]
    )
    color = _score_color(r.overall_score if r.answered else None)
    answered = f"{r.answered} of {r.planned} questions answered" if r.planned else f"{r.answered} questions answered"
    score_box = (
        '<table role="presentation" cellpadding="0" cellspacing="0" style="width:100%;'
        'border:1px solid #c5d8ea;border-radius:10px;background:#f4f8fc;"><tr>'
        f'<td style="padding:14px 18px;width:130px;font-size:30px;font-weight:bold;color:{color};">'
        f'{_e(_fmt(r.overall_score))}<span style="font-size:14px;color:#6b7c8f;font-weight:normal;"> / 10</span></td>'
        f'<td style="padding:14px 18px;"><div style="font-size:16px;font-weight:bold;color:{color};">{_e(r.decision)}</div>'
        f'<div style="font-size:13px;color:#6b7c8f;margin-top:2px;">{_e(answered)}</div></td></tr></table>'
    )
    if r.category_scores:
        rows = "".join(
            f'<tr><td style="padding:4px 0;">{_e(label)}</td>'
            f'<td style="padding:4px 0;text-align:right;font-weight:bold;color:{_score_color(avg)};">{avg:.1f}/10</td>'
            f'<td style="padding:4px 0 4px 10px;text-align:right;color:#6b7c8f;font-size:12px;">{count} answered</td></tr>'
            for label, avg, count in r.category_scores
        )
        score_box += (
            '<table role="presentation" cellpadding="0" cellspacing="0" '
            f'style="width:100%;margin-top:10px;font-size:14px;">{rows}</table>'
        )

    body = [
        '<tr><td style="padding:26px 28px 0;">'
        f'<p style="margin:0 0 12px;font-size:15px;">Hi,</p>'
        f'<p style="margin:0;font-size:15px;line-height:1.55;"><strong>{_e(r.candidate_name)}</strong> '
        f'has been selected for the <strong>L1 interview</strong> for <strong>{_e(r.job_title)}</strong>. '
        "Below is the candidate's AI screening report and the L1 questions prepared "
        "for the candidate.</p>"
        + (
            f'<p style="margin:12px 0 0;padding:10px 14px;background:#fff8e6;border-left:3px solid #f5a524;'
            f'font-size:14px;line-height:1.5;"><strong>Note from {_e(r.hr_name)}:</strong> {_e(r.note)}</p>'
            if r.note
            else ""
        )
        + "</td></tr>",
        section(
            "Candidate",
            f'<p style="margin:0 0 6px;font-size:17px;font-weight:bold;">{_e(r.candidate_name)}</p>'
            f'<table role="presentation" cellpadding="0" cellspacing="0" style="font-size:14px;">{details}</table>',
        ),
        section("Screening result", score_box),
    ]
    if r.summary_points:
        items = "".join(f'<li style="margin:0 0 6px;">{_e(p)}</li>' for p in r.summary_points)
        body.append(
            section("AI summary", f'<ul style="margin:0;padding-left:18px;font-size:14px;line-height:1.5;">{items}</ul>')
        )
    if r.answers:
        items = "".join(
            '<tr><td style="padding:10px 0;border-top:1px solid #e3ecf5;vertical-align:top;">'
            f'<div style="font-size:12px;color:#6b7c8f;">{i}. {_e(a.category)}</div>'
            f'<div style="font-size:14px;margin:2px 0 4px;">{_e(a.question)}</div>'
            + (f'<div style="font-size:13px;color:#4a5a6a;line-height:1.45;">{_e(a.feedback)}</div>' if a.feedback else "")
            + "</td>"
            f'<td style="padding:10px 0 10px 12px;border-top:1px solid #e3ecf5;vertical-align:top;'
            f'text-align:right;white-space:nowrap;font-weight:bold;color:{_score_color(a.score)};">{_e(_fmt(a.score))}/10</td></tr>'
            for i, a in enumerate(r.answers, 1)
        )
        body.append(
            section(
                "Screening answers",
                f'<table role="presentation" cellpadding="0" cellspacing="0" style="width:100%;">{items}</table>',
            )
        )
    if r.l1_questions:
        rows = []
        for i, q in enumerate(r.l1_questions, 1):
            focus = " · ".join(
                filter(None, [q.get("skill_focus"), _DEPTH_LABELS.get(str(q.get("answer_depth")))])
            )
            keywords = q.get("expected_keywords")
            look_for = (
                f'<div style="font-size:12px;color:#6b7c8f;margin-top:4px;">Look for: '
                f'{_e(", ".join(str(k) for k in keywords))}</div>'
                if isinstance(keywords, list) and keywords
                else ""
            )
            rows.append(
                '<tr><td style="padding:10px 0;border-top:1px solid #e3ecf5;">'
                + (f'<div style="font-size:12px;color:#2b7fd4;">{_e(focus)}</div>' if focus else "")
                + f'<div style="font-size:14px;margin-top:2px;"><strong>{i}.</strong> {_e(q["question"])}</div>'
                + look_for
                + "</td></tr>"
            )
        l1_body = f'<table role="presentation" cellpadding="0" cellspacing="0" style="width:100%;">{"".join(rows)}</table>'
    else:
        l1_body = '<p style="margin:0;font-size:14px;color:#6b7c8f;">No L1 questions were generated for this candidate.</p>'
    body.append(section(f"L1 questions ({len(r.l1_questions)})", l1_body))
    url = html.escape(r.profile_url, quote=True)
    body.append(
        '<tr><td align="center" style="padding:24px 28px 8px;">'
        f'<a href="{url}" style="display:inline-block;background:#2b7fd4;color:#ffffff;text-decoration:none;'
        'font-size:14px;font-weight:bold;padding:11px 24px;border-radius:8px;">'
        "Open full analysis in EZScreen</a>"
        '<div style="font-size:12px;color:#6b7c8f;margin-top:6px;">Transcript and recording · EZScreen login needed</div>'
        "</td></tr>"
    )
    body.append(
        '<tr><td style="padding:16px 28px 26px;font-size:14px;">'
        f"Regards,<br>{_e(r.hr_name)}</td></tr>"
    )
    return (
        "<!DOCTYPE html><html><body style=\"margin:0;padding:0;background:#f4f8fc;"
        'font-family:Arial,Helvetica,sans-serif;color:#1f2933;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="background:#f4f8fc;padding:24px 12px;"><tr><td align="center">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="max-width:640px;background:#ffffff;border:1px solid #c5d8ea;border-radius:12px;">'
        + "".join(body)
        + "</table></td></tr></table></body></html>"
    )


def send_l1_report(
    db: Session,
    *,
    application: Application,
    actor: User,
    recipients: list[str],
    note: str | None = None,
) -> dict[str, Any]:
    if application.status != ApplicationStatus.shortlist_for_l1:
        raise L1ReportError("Select the candidate for L1 before sending the report")
    session = _latest_completed_screening(db, application.id)
    if session is None or session.analysis is None:
        raise L1ReportError("This candidate has no completed screening to report on")

    report = _build_report(application, session, actor, note)
    hr_email = (actor.email or "").strip().lower() or None
    result = email_service.send_email(
        recipients=recipients,
        subject=f"L1 interview · {report.candidate_name} · {report.job_title} — screening report",
        text_body=_report_text(report),
        html_body=_report_html(report),
        cc=[hr_email] if hr_email else None,
        reply_to=hr_email,
    )
    if not result.get("sent"):
        raise L1ReportDeliveryError("The report email could not be sent. Please try again.")

    append_timeline_event(
        db,
        application=application,
        event_type=TimelineEventType.l1_report_sent,
        actor_id=actor.id,
        actor_type=TimelineActorType.user,
        from_status=application.status,
        to_status=application.status,
        metadata={
            "recipients": recipients,
            "interview_session_id": str(session.id),
            **({"note": report.note} if report.note else {}),
        },
    )
    db.commit()
    return {"recipients": recipients, "cc": [hr_email] if hr_email else [], "mode": result.get("mode")}
