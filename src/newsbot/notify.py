"""Notification helper via ntfy or SMTP email."""

from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage

import httpx

from newsbot.config import NotificationConfig
from newsbot.logging_setup import log_kv

logger = logging.getLogger(__name__)


def send_notification(
    cfg: NotificationConfig,
    title: str,
    body: str,
    html_body: str | None = None,
) -> bool:
    """Send a notification via ntfy or SMTP if configured. Returns True if sent."""
    if cfg.ntfy_url and cfg.ntfy_topic:
        url = f"{cfg.ntfy_url.rstrip('/')}/{cfg.ntfy_topic.lstrip('/')}"
        try:
            resp = httpx.post(url, content=body.encode("utf-8"), headers={"Title": title}, timeout=10.0)
            resp.raise_for_status()
            log_kv(logger, logging.INFO, "notification_sent", channel="ntfy", title=title)
            return True
        except Exception as exc:
            log_kv(logger, logging.ERROR, "notification_failed", channel="ntfy", error=str(exc))
            return False

    if cfg.smtp_host and cfg.smtp_to and cfg.smtp_from:
        msg = EmailMessage()
        msg["Subject"] = title
        msg["From"] = cfg.smtp_from
        msg["To"] = cfg.smtp_to
        msg.set_content(body)
        if html_body:
            msg.add_alternative(html_body, subtype="html")
        try:
            with smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=15) as server:
                server.starttls()
                if cfg.smtp_user and cfg.smtp_password:
                    server.login(cfg.smtp_user, cfg.smtp_password)
                server.send_message(msg)
            log_kv(logger, logging.INFO, "notification_sent", channel="smtp", title=title)
            return True
        except Exception as exc:
            log_kv(logger, logging.ERROR, "notification_failed", channel="smtp", error=str(exc))
            return False

    return False
