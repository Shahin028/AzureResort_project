"""SMTP email sender for account verification OTPs with structured log fallback."""

import asyncio
import logging
import smtplib
from email.message import EmailMessage

from app.config import settings
from app.logging_config import log_event

logger = logging.getLogger("hotel.bff.email")


def _send_smtp_sync(to_email: str, display_name: str, code: str) -> None:
    msg = EmailMessage()
    msg["Subject"] = "Azure & Oak Home Stays — Verify Your Account"
    msg["From"] = settings.SMTP_FROM
    msg["To"] = to_email
    msg.set_content(
        f"Hello {display_name},\n\n"
        f"Your Azure & Oak Home Stays verification code is: {code}\n\n"
        "This code verifies your account for check-in, billing, and digital room keys.\n"
    )
    with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=8) as server:
        server.starttls()
        if settings.SMTP_USER and settings.SMTP_PASS:
            server.login(settings.SMTP_USER, settings.SMTP_PASS)
        server.send_message(msg)


async def send_verification_email(to_email: str, display_name: str, code: str) -> bool:
    """Send real SMTP OTP when configured; otherwise log locally without blocking signup."""
    if not settings.SMTP_HOST:
        log_event(
            logger,
            logging.INFO,
            "otp_dispatched_local",
            f"SMTP not configured; generated OTP for {to_email}",
            email=to_email,
        )
        return False

    try:
        await asyncio.to_thread(_send_smtp_sync, to_email, display_name, code)
        log_event(
            logger,
            logging.INFO,
            "otp_email_sent",
            f"Sent verification email to {to_email}",
            email=to_email,
        )
        return True
    except Exception as exc:
        log_event(
            logger,
            logging.WARNING,
            "otp_email_failed",
            f"SMTP send failed for {to_email}: {exc}",
            email=to_email,
        )
        return False
