"""Email delivery — SMTP if configured, console fallback for dev."""
import logging
import os

log = logging.getLogger(__name__)

_FROM = os.getenv("SMTP_FROM", "noreply@flow.app")
_APP_URL = os.getenv("APP_URL", "http://localhost:3000").rstrip("/")
_FRONTEND_URL = (os.getenv("FRONTEND_URL") or _APP_URL).rstrip("/")


async def send_email(to: str, subject: str, html: str) -> None:
    smtp_host = os.getenv("SMTP_HOST")
    if not smtp_host:
        log.info("[EMAIL] to=%s subject=%s\n%s", to, subject, html)
        return
    try:
        import aiosmtplib
        from email.mime.multipart import MIMEMultipart
        from email.mime.text import MIMEText

        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = _FROM
        msg["To"] = to
        msg.attach(MIMEText(html, "html"))

        await aiosmtplib.send(
            msg,
            hostname=smtp_host,
            port=int(os.getenv("SMTP_PORT", "587")),
            username=os.getenv("SMTP_USER"),
            password=os.getenv("SMTP_PASS"),
            start_tls=True,
        )
    except Exception:
        log.exception("Failed to send email to %s", to)
        raise


async def send_verification_email(to: str, token: str) -> None:
    url = f"{_FRONTEND_URL}/verify-email?token={token}"
    await send_email(
        to,
        "Verify your Flow account",
        f"""
        <p>Welcome to Flow! Click the link below to verify your email address:</p>
        <p><a href="{url}">{url}</a></p>
        <p>This link expires in 24 hours.</p>
        """,
    )


async def send_password_reset_email(to: str, token: str) -> None:
    # The reset form lives in the frontend. APP_URL is the API's own address
    # in production, and its catch-all redirect used to drop ?token=, so the
    # link opened a reset page with no token.
    url = f"{_FRONTEND_URL}/reset-password?token={token}"
    await send_email(
        to,
        "Reset your Flow password",
        f"""
        <p>You requested a password reset. Click the link below:</p>
        <p><a href="{url}">{url}</a></p>
        <p>This link expires in 1 hour. If you didn't request this, ignore this email.</p>
        """,
    )
