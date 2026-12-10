"""Transactional email for contact-form leads."""

from __future__ import annotations

import logging
from email.utils import parseaddr

from django.conf import settings
from django.core.mail import EmailMessage
from django.template.loader import render_to_string
from django.utils import timezone

from .models import ContactLead

logger = logging.getLogger(__name__)

AUTO_REPLY_SUBJECT_TEMPLATE = "leads/emails/auto_reply_subject.txt"
AUTO_REPLY_BODY_TEMPLATE = "leads/emails/auto_reply_body.txt"
NOTIFICATION_BODY_TEMPLATE = "leads/emails/notification_body.txt"


def _send(*, subject: str, body: str, to: list[str], reply_to=None) -> bool:
    """Send one plain-text email. Never raises; returns True on success."""
    recipients = [addr for addr in (to or []) if addr]
    if not recipients:
        return False
    try:
        message = EmailMessage(
            subject=subject,
            body=body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=recipients,
            reply_to=list(reply_to or []),
        )
        message.send(fail_silently=False)
    except Exception:
        logger.exception(
            "Contact lead email failed: subject=%r to=%s", subject, recipients
        )
        return False
    return True


def send_auto_reply(lead: ContactLead) -> bool:
    ctx = {"lead": lead}
    subject = render_to_string(AUTO_REPLY_SUBJECT_TEMPLATE, ctx).strip()
    body = render_to_string(AUTO_REPLY_BODY_TEMPLATE, ctx).strip()
    sent = _send(subject=subject, body=body, to=[lead.email])
    if sent:
        lead.auto_reply_sent_at = timezone.now()
        lead.save(update_fields=["auto_reply_sent_at", "updated_at"])
    return sent


def notification_recipients() -> list[str]:
    """Where the sales copy goes: configured inbox(es), else the sending mailbox."""
    configured = [
        addr
        for addr in (getattr(settings, "CONTACT_NOTIFY_EMAILS", []) or [])
        if addr
    ]
    if configured:
        return configured
    host_user = (getattr(settings, "EMAIL_HOST_USER", "") or "").strip()
    if host_user:
        return [host_user]
    _, fallback = parseaddr(getattr(settings, "DEFAULT_FROM_EMAIL", "") or "")
    return [fallback] if fallback else []


def send_internal_notification(lead: ContactLead) -> bool:
    recipients = notification_recipients()
    if not recipients:
        logger.warning(
            "CONTACT_NOTIFY_EMAILS is empty; skipping lead notification "
            "(lead id=%s).",
            lead.pk,
        )
        return False
    body = render_to_string(NOTIFICATION_BODY_TEMPLATE, {"lead": lead}).strip()
    sent = _send(
        subject=f"New clinic enquiry: {lead.full_name}",
        body=body,
        to=recipients,
        reply_to=[lead.email],
    )
    if sent:
        lead.notified_at = timezone.now()
        lead.save(update_fields=["notified_at", "updated_at"])
    return sent


def handle_new_lead(lead: ContactLead) -> None:
    """Best-effort emailing; a failed send must never lose a captured lead."""
    try:
        send_auto_reply(lead)
    except Exception:
        logger.exception("Auto-reply failed for lead %s", lead.pk)
    try:
        send_internal_notification(lead)
    except Exception:
        logger.exception("Internal notification failed for lead %s", lead.pk)
