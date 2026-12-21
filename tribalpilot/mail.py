# Copyright (C) 2026 TribalPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Org email — signup confirmation links.

SMTP comes from TRIBALPILOT_SMTP_* config. When no SMTP host is configured
(dev/local installs) send_confirmation returns the link itself so the
API can hand it back to the UI instead of pretending mail was sent.
"""

from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage

from . import config

log = logging.getLogger(__name__)


def confirm_link(token: str) -> str:
    return f"{config.BASE_URL}/api/auth/confirm?token={token}"


def reset_link(token: str) -> str:
    return f"{config.BASE_URL}/api/auth/reset?token={token}"


def _send(to: str, subject: str, body: str) -> None:
    msg = EmailMessage()
    msg["From"] = config.SMTP_FROM or "tribalpilot@localhost"
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    # 465 is implicit TLS (SMTP_SSL); other ports are plain then
    # upgraded via STARTTLS when TRIBALPILOT_SMTP_TLS is on
    ssl = config.SMTP_PORT == 465
    cls = smtplib.SMTP_SSL if ssl else smtplib.SMTP
    with cls(config.SMTP_HOST, config.SMTP_PORT, timeout=15) as s:
        if config.SMTP_TLS and not ssl:
            s.starttls()
        if config.SMTP_USER:
            s.login(config.SMTP_USER, config.SMTP_PASS)
        s.send_message(msg)
    log.info("mail → %s: %s", to, subject)


def send_reset(to: str, token: str) -> str | None:
    """Send the password-reset email. Returns None when mail was sent,
    or the link itself when SMTP isn't configured (dev fallback)."""
    link = reset_link(token)
    if not config.SMTP_HOST:
        log.info("no SMTP — reset link for %s returned to caller", to)
        return link
    _send(to, "Reset your TribalPilot password",
          "Someone asked for a TribalPilot password reset for this address —"
          "\nopen this link to set a new one:\n\n"
          f"{link}\n\nIf it wasn't you, ignore this email.\n")
    return None


def send_confirmation(to: str, token: str) -> str | None:
    """Send the confirm email. Returns None when mail was sent, or the
    link itself when SMTP isn't configured (dev fallback)."""
    link = confirm_link(token)
    if not config.SMTP_HOST:
        log.info("no SMTP — confirm link for %s returned to caller", to)
        return link
    _send(to, "Confirm your TribalPilot account",
          "Confirm your TribalPilot expert account — open this link:\n\n"
          f"{link}\n\nIf you didn't sign up, ignore this email.\n")
    return None
