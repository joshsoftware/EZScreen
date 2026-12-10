"""Outbound email helpers. Local/dev logs to console until SMTP is wired."""

from __future__ import annotations

import base64
import html
import logging
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr
from datetime import datetime
from typing import TypedDict

from src.config.settings import settings

logger = logging.getLogger(__name__)

__all__ = [
    "ApplicationConfirmationPayload",
    "ApplicationConfirmationResult",
    "CandidateFeedbackEmailPayload",
    "EmailResult",
    "ScreeningInvitePayload",
    "ScreeningInviteResult",
    "send_application_confirmation",
    "send_candidate_feedback_email",
    "send_email",
    "send_screening_invite",
]


@dataclass(frozen=True)
class ApplicationConfirmationPayload:
    to_email: str
    candidate_name: str
    job_title: str
    organization_name: str | None = None


class ApplicationConfirmationResult(TypedDict, total=False):
    sent: bool
    mode: str
    recipients: list[str]
    subject: str
    from_email: str
    reason: str


@dataclass(frozen=True)
class ScreeningInvitePayload:
    to_emails: list[str]
    candidate_name: str
    job_title: str
    scheduled_at: datetime
    duration_minutes: int
    gmeet_link: str
    time_zone: str | None = None
    comment: str | None = None


class ScreeningInviteResult(TypedDict, total=False):
    sent: bool
    mode: str
    recipients: list[str]
    subject: str
    from_email: str
    reason: str


def _format_when(scheduled_at: datetime, time_zone: str | None) -> str:
    local = scheduled_at.astimezone()
    stamp = local.strftime("%a %d %b %Y, %H:%M %Z")
    if time_zone:
        return f"{stamp} ({time_zone})"
    return stamp


def _build_screening_invite_body(payload: ScreeningInvitePayload) -> str:
    when = _format_when(payload.scheduled_at, payload.time_zone)
    lines = [
        f"Hi {payload.candidate_name},",
        "",
        f"You are invited to an AI screening for {payload.job_title}.",
        "",
        f"When: {when}",
        f"Duration: {payload.duration_minutes} minutes",
        f"Meet link: {payload.gmeet_link}",
    ]
    if payload.comment:
        lines.extend(["", f"Note: {payload.comment}"])
    lines.extend(
        [
            "",
            "Please join on time using the Meet link above.",
            "",
            "— EZScreen",
        ]
    )
    return "\n".join(lines)


def _build_application_confirmation_body(payload: ApplicationConfirmationPayload) -> str:
    org_line = (
        f" at {payload.organization_name}"
        if payload.organization_name
        else ""
    )
    lines = [
        f"Hi {payload.candidate_name},",
        "",
        f"Thank you for applying for {payload.job_title}{org_line}.",
        "",
        "We have received your application and resume. Our team will review your "
        "profile and get back to you with next steps.",
        "",
        "— EZScreen",
    ]
    return "\n".join(lines)


def send_application_confirmation(
    payload: ApplicationConfirmationPayload,
) -> ApplicationConfirmationResult:

    """
    Send application submission confirmation email.

    Dev default: log the message (EMAIL_MODE=console).
    """
    recipient = payload.to_email.strip().lower()
    recipients = [recipient] if recipient else []
    subject = f"Application received · {payload.job_title}"
    body = _build_application_confirmation_body(payload)
    mode = (getattr(settings, "email_mode", None) or "console").strip().lower()
    from_email = (settings.email_from or "noreply@ezscreen.io").strip()


    if not recipients:
        logger.warning("Application confirmation skipped — no recipient email")
        return {
            "sent": False,
            "mode": mode,
            "recipients": [],
            "subject": subject,
            "from_email": from_email,
            "reason": "no_recipients",
        }

    if mode != "console":
        logger.warning(
            "EMAIL_MODE=%s is not implemented yet; falling back to console",
            mode,
        )
        mode = "console"
    
   

    logger.info(
        "Application confirmation email (%s)\nFrom: %s\nTo: %s\nSubject: %s\n%s",
        mode,
        from_email,
        ", ".join(recipients),
        subject,
        body,
    )
    # TODO: Replace print with logger.info() once logging configuration is fixed.
    print(
    f"Application confirmation email send successfully "
    f"for {', '.join(recipients)}"  
    )

    return {
        "sent": True,
        "mode": mode,
        "recipients": recipients,
        "subject": subject,
        "from_email": from_email,
    }


def send_screening_invite(payload: ScreeningInvitePayload) -> ScreeningInviteResult:
    """
    Send screening invite email.

    Dev default: log the message (EMAIL_MODE=console).
    Real SMTP/SendGrid can be added later behind EMAIL_MODE=smtp.
    """
    recipients = list(dict.fromkeys(payload.to_emails))
    subject = f"EZScreen screening invite · {payload.job_title}"
    body = _build_screening_invite_body(payload)
    mode = (getattr(settings, "email_mode", None) or "console").strip().lower()
    from_email = (settings.email_from or "noreply@ezscreen.io").strip()

    if not recipients:
        logger.warning("Screening invite skipped — no recipient emails")
        return {
            "sent": False,
            "mode": mode,
            "recipients": [],
            "subject": subject,
            "from_email": from_email,
            "reason": "no_recipients",
        }

    if mode != "console":
        # Placeholder for future providers; keep console until SMTP is configured.
        logger.warning(
            "EMAIL_MODE=%s is not implemented yet; falling back to console",
            mode,
        )
        mode = "console"

    logger.info(
        "Screening invite email (%s)\nFrom: %s\nTo: %s\nSubject: %s\n%s",
        mode,
        from_email,
        ", ".join(recipients),
        subject,
        body,
    )
    return {
        "sent": True,
        "mode": mode,
        "recipients": recipients,
        "subject": subject,
        "from_email": from_email,
    }


class EmailResult(TypedDict, total=False):
    sent: bool
    mode: str
    recipients: list[str]
    subject: str
    from_email: str
    reason: str


def _build_message(
    recipients: list[str],
    subject: str,
    text_body: str,
    html_body: str | None,
    *,
    cc: list[str] | None = None,
    reply_to: str | None = None,
) -> EmailMessage:
    from_email = (settings.email_from or "noreply@ezscreen.io").strip()
    message = EmailMessage()
    message["From"] = formataddr((settings.email_from_name or "EZScreen", from_email))
    message["To"] = ", ".join(recipients)
    if cc:
        message["Cc"] = ", ".join(cc)
    if reply_to:
        message["Reply-To"] = reply_to
    message["Subject"] = subject
    message.set_content(text_body)
    if html_body:
        message.add_alternative(html_body, subtype="html")
    return message


_GMAIL_SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"


def _deliver_gmail(
    result: EmailResult,
    message: EmailMessage,
    subject: str,
) -> EmailResult:
    """Send through the Gmail API as the Google account behind the Meet invites.

    Uses the same GOOGLE_OAUTH_* (or service account) credentials as Calendar;
    that login must also grant the gmail.send scope. EMAIL_FROM should be the
    account's own address (or one of its Gmail "send as" aliases)."""
    from src.services.meet_link_service import (
        GMAIL_SEND_SCOPE,
        google_access_token,
        google_http_client,
    )

    recipients = result.get("recipients") or []
    raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
    try:
        token = google_access_token((GMAIL_SEND_SCOPE,))
        with google_http_client(timeout=20.0) as client:
            response = client.post(
                _GMAIL_SEND_URL,
                headers={"Authorization": f"Bearer {token}"},
                json={"raw": raw},
            )
        response.raise_for_status()
    except Exception as exc:  # token refresh, network or Gmail API error
        detail = ""
        response = getattr(exc, "response", None)
        if response is not None:
            detail = f" — {response.text[:300]}"
        logger.error(
            "Email could not be sent via Gmail: %s%s (subject=%r, recipients=%d)",
            exc,
            detail,
            subject,
            len(recipients),
        )
        return {**result, "reason": "gmail_error"}

    logger.info("Email sent via Gmail (subject=%r, recipients=%d)", subject, len(recipients))
    return {**result, "sent": True}


def _deliver(
    *,
    recipients: list[str],
    subject: str,
    text_body: str,
    html_body: str | None = None,
    cc: list[str] | None = None,
    reply_to: str | None = None,
) -> EmailResult:
    """Send one email: EMAIL_MODE=gmail / smtp sends it, anything else only logs it."""
    mode = (settings.email_mode or "console").strip().lower()
    from_email = (settings.email_from or "noreply@ezscreen.io").strip()
    result: EmailResult = {
        "sent": False,
        "mode": mode,
        "recipients": recipients,
        "subject": subject,
        "from_email": from_email,
    }
    if not recipients:
        return {**result, "reason": "no_recipients"}

    message = _build_message(
        recipients, subject, text_body, html_body, cc=cc, reply_to=reply_to
    )
    if mode == "gmail":
        return _deliver_gmail(result, message, subject)

    if mode != "smtp" or not settings.smtp_host:
        if mode == "smtp":
            logger.warning("EMAIL_MODE=smtp but SMTP_HOST is not set; logging the email instead")
        logger.info(
            "Email (console)\nFrom: %s\nTo: %s\nCc: %s\nSubject: %s\n%s",
            from_email,
            ", ".join(recipients),
            ", ".join(cc or []),
            subject,
            text_body,
        )
        return {**result, "sent": True, "mode": "console"}

    try:
        smtp_class = smtplib.SMTP_SSL if settings.smtp_use_ssl else smtplib.SMTP
        with smtp_class(
            settings.smtp_host, settings.smtp_port, timeout=settings.smtp_timeout_seconds
        ) as client:
            if settings.smtp_use_tls and not settings.smtp_use_ssl:
                client.starttls()
            if settings.smtp_username:
                client.login(settings.smtp_username, settings.smtp_password or "")
            client.send_message(message)
    except (smtplib.SMTPException, OSError) as exc:
        logger.error(
            "Email could not be sent: %s (subject=%r, recipients=%d)",
            exc,
            subject,
            len(recipients),
        )
        return {**result, "reason": "smtp_error"}

    logger.info("Email sent via SMTP (subject=%r, recipients=%d)", subject, len(recipients))
    return {**result, "sent": True}


@dataclass(frozen=True)
class CandidateFeedbackEmailPayload:
    to_email: str
    candidate_name: str
    job_title: str
    feedback_url: str
    organization_name: str | None = None


def _feedback_email_text(payload: CandidateFeedbackEmailPayload) -> str:
    org = f" at {payload.organization_name}" if payload.organization_name else ""
    return "\n".join(
        [
            f"Hi {payload.candidate_name},",
            "",
            f"Thank you for attending the AI screening interview for the "
            f"{payload.job_title} role{org}. We appreciate the time you took to speak with us.",
            "",
            "Our hiring team will now review your interview, and we will let you know "
            "the outcome and next steps soon.",
            "",
            "We would also love to hear how the interview went for you. This short form "
            "is optional, takes about a minute, and does not affect your result:",
            payload.feedback_url,
            "",
            "Best regards,",
            f"{payload.organization_name or 'The'} hiring team",
        ]
    )


def _feedback_email_html(payload: CandidateFeedbackEmailPayload) -> str:
    name = html.escape(payload.candidate_name)
    job = html.escape(payload.job_title)
    org_name = html.escape(payload.organization_name) if payload.organization_name else None
    org = f" at {org_name}" if org_name else ""
    url = html.escape(payload.feedback_url, quote=True)
    team = f"{org_name} hiring team" if org_name else "The hiring team"
    return f"""\
<!DOCTYPE html>
<html>
  <body style="margin:0;padding:0;background:#f4f8fc;font-family:Arial,Helvetica,sans-serif;color:#1f2933;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f4f8fc;padding:24px 12px;">
      <tr><td align="center">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0"
               style="max-width:560px;background:#ffffff;border:1px solid #c5d8ea;border-radius:12px;">
          <tr><td style="padding:28px 28px 8px;">
            <p style="margin:0 0 16px;font-size:16px;">Hi {name},</p>
            <p style="margin:0 0 14px;font-size:15px;line-height:1.55;">
              Thank you for attending the AI screening interview for the
              <strong>{job}</strong> role{org}. We appreciate the time you took to speak with us.
            </p>
            <p style="margin:0 0 14px;font-size:15px;line-height:1.55;">
              Our hiring team will now review your interview, and we will let you know
              the outcome and next steps soon.
            </p>
            <p style="margin:0 0 20px;font-size:15px;line-height:1.55;">
              We would also love to hear how the interview went for you. This short form is
              optional, takes about a minute, and does not affect your result.
            </p>
          </td></tr>
          <tr><td align="center" style="padding:0 28px 24px;">
            <a href="{url}"
               style="display:inline-block;background:#2b7fd4;color:#ffffff;text-decoration:none;
                      font-size:15px;font-weight:bold;padding:12px 28px;border-radius:8px;">
              Share your feedback
            </a>
          </td></tr>
          <tr><td style="padding:0 28px 28px;">
            <p style="margin:0;font-size:15px;line-height:1.55;">Best regards,<br>{team}</p>
          </td></tr>
        </table>
        <p style="max-width:560px;margin:14px auto 0;font-size:12px;color:#6b7c8f;line-height:1.5;">
          If the button doesn't work, copy this link into your browser:<br>
          <a href="{url}" style="color:#2b7fd4;word-break:break-all;">{url}</a>
        </p>
      </td></tr>
    </table>
  </body>
</html>
"""


def send_candidate_feedback_email(payload: CandidateFeedbackEmailPayload) -> EmailResult:
    """Thank the candidate for the screening and invite them to the feedback form."""
    recipient = payload.to_email.strip().lower()
    return _deliver(
        recipients=[recipient] if recipient else [],
        subject=f"Thank you for your interview · {payload.job_title}",
        text_body=_feedback_email_text(payload),
        html_body=_feedback_email_html(payload),
    )


def send_email(
    *,
    recipients: list[str],
    subject: str,
    text_body: str,
    html_body: str | None = None,
    cc: list[str] | None = None,
    reply_to: str | None = None,
) -> EmailResult:
    """Send (or, in console mode, log) one email with the configured provider."""
    return _deliver(
        recipients=list(dict.fromkeys(recipients)),
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        cc=[c for c in dict.fromkeys(cc or []) if c not in recipients] or None,
        reply_to=reply_to,
    )
