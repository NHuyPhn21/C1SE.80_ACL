"""SMTP email delivery for password-reset links."""

from __future__ import annotations

from email.message import EmailMessage
import os
import smtplib


class PasswordResetDeliveryError(RuntimeError):
    """A user-safe password-reset email delivery failure."""


def _is_real_value(val: str) -> bool:
    cleaned = val.strip()
    if not cleaned:
        return False
    placeholders = (
        "your_",
        "replace_",
        "dan_16_ky_tu",
        "<",
    )
    return not cleaned.lower().startswith(placeholders)


def _smtp_credentials() -> tuple[str, int, str, str, str, str]:
    host = os.getenv("SMTP_HOST", "smtp.gmail.com").strip() or "smtp.gmail.com"
    try:
        port = int(os.getenv("SMTP_PORT", "587").strip())
    except ValueError:
        port = 587
    user = os.getenv("SMTP_USER", "").strip()
    raw_pass = os.getenv("SMTP_PASSWORD", "").strip()
    sender_name = (
        os.getenv("SMTP_FROM_NAME", "ACL Studio — Automated Comic Localization").strip()
        or "ACL Studio"
    )
    sender_email = os.getenv("SMTP_FROM_EMAIL", "").strip()
    if not _is_real_value(sender_email):
        sender_email = user
    if _is_real_value(user) and _is_real_value(raw_pass):
        # Google App Passwords are often copied with spaces ("abcd efgh ijkl mnop")
        clean_pass = raw_pass.replace(" ", "") if "gmail" in host.lower() else raw_pass
        return host, port, user, clean_pass, sender_name, sender_email
    return host, port, "", "", sender_name, sender_email


def is_email_delivery_configured() -> bool:
    """Return True if SMTP credentials are configured and ready."""
    _, _, smtp_user, smtp_pass, _, _ = _smtp_credentials()
    return bool(smtp_user and smtp_pass)


def ensure_password_reset_delivery_ready() -> None:
    """Fail before creating a token when transactional SMTP email is unavailable."""
    if not is_email_delivery_configured():
        raise PasswordResetDeliveryError(
            "Password reset email (SMTP) is not configured. Please contact the administrator."
        )


def send_password_reset_email(email: str, reset_link: str) -> None:
    """Deliver a password-reset link through SMTP STARTTLS, or raise a safe error."""
    ensure_password_reset_delivery_ready()

    plain_body = (
        "Use this single-use link to reset your ACL Studio password. "
        f"The link expires in 15 minutes:\n\n{reset_link}"
    )
    html_body = (
        "<p>Use this single-use link to reset your ACL Studio "
        "password. It expires in 15 minutes.</p>"
        f'<p><a href="{reset_link}">Reset password</a></p>'
    )

    host, port, smtp_user, smtp_pass, sender_name, sender_email = _smtp_credentials()
    msg = EmailMessage()
    msg["Subject"] = "Reset your ACL Studio password"
    msg["From"] = f"{sender_name} <{sender_email}>"
    msg["To"] = email
    msg.set_content(plain_body)
    msg.add_alternative(html_body, subtype="html")

    try:
        with smtplib.SMTP(host, port, timeout=12) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(smtp_user, smtp_pass)
            server.send_message(msg)
    except Exception as exc:
        raise PasswordResetDeliveryError(
            "The reset email could not be sent. Please try again later."
        ) from exc
