from __future__ import annotations

import json
from html import escape
from smtplib import SMTPException, SMTPResponseException
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.mail import get_connection, send_mail

BREVO_EMAIL_ENDPOINT = "https://api.brevo.com/v3/smtp/email"


class EmailDeliveryError(RuntimeError):
    pass


def send_password_reset_email(*, email: str, name: str, uid: str, token: str) -> None:
    reset_url = f"{settings.FRONTEND_URL.rstrip('/')}/reset-password?{urlencode({'uid': uid, 'token': token})}"
    subject = "Reset your NairaFlow password"
    text_body = (
        f"Hello {name},\n\nWe received a request to reset the password for your NairaFlow account.\n\n"
        f"Reset your password using this secure link:\n{reset_url}\n\n"
        "This link expires in one hour and can only be used once. If you did not request a reset, "
        "you can safely ignore this email. Your password will not change.\n\nNairaFlow Support"
    )
    html_body = (
        '<!doctype html><html><body style="margin:0;padding:0;background:#f2f5f4;color:#172321;'
        'font-family:Arial,Helvetica,sans-serif">'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" '
        'style="background:#f2f5f4;padding:32px 12px"><tr><td align="center">'
        '<table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" '
        'style="max-width:560px;background:#ffffff;border:1px solid #dce5e2;border-radius:8px">'
        '<tr><td style="padding:28px 32px 12px;font-size:20px;font-weight:bold;color:#126b5b">NairaFlow</td></tr>'
        '<tr><td style="padding:12px 32px 32px">'
        '<h1 style="margin:0 0 16px;font-size:24px;line-height:1.3;color:#172321">Reset your password</h1>'
        f'<p style="margin:0 0 16px;font-size:16px;line-height:1.6">Hello {escape(name)},</p>'
        '<p style="margin:0 0 24px;font-size:16px;line-height:1.6">We received a request to reset the password '
        'for your NairaFlow account. Use the button below to choose a new password.</p>'
        f'<p style="margin:0 0 24px"><a href="{escape(reset_url, quote=True)}" '
        'style="display:inline-block;padding:13px 22px;background:#126b5b;color:#ffffff;text-decoration:none;'
        'font-size:16px;font-weight:bold;border-radius:4px">Reset password</a></p>'
        '<p style="margin:0 0 16px;font-size:14px;line-height:1.6;color:#4e5e5a">'
        'This secure link expires in one hour and can only be used once.</p>'
        '<p style="margin:0;font-size:14px;line-height:1.6;color:#4e5e5a">If you did not request this, '
        'ignore this email. Your password will not change.</p>'
        '</td></tr><tr><td style="padding:18px 32px;border-top:1px solid #e8eeec;font-size:12px;'
        'line-height:1.5;color:#687874">NairaFlow Support</td></tr>'
        '</table></td></tr></table></body></html>'
    )

    if settings.EMAIL_PROVIDER == "console":
        send_mail(
            subject,
            text_body,
            settings.BREVO_SENDER_EMAIL or None,
            [email],
            fail_silently=False,
            html_message=html_body,
        )
        return
    if settings.EMAIL_PROVIDER == "gmail":
        if not settings.GMAIL_SMTP_USER or not settings.GMAIL_APP_PASSWORD:
            raise EmailDeliveryError("Gmail SMTP settings are incomplete.")

        connection = get_connection(
            "django.core.mail.backends.smtp.EmailBackend",
            fail_silently=False,
            host="smtp.gmail.com",
            port=587,
            username=settings.GMAIL_SMTP_USER,
            password=settings.GMAIL_APP_PASSWORD.replace(" ", ""),
            use_tls=True,
            timeout=settings.GMAIL_SMTP_TIMEOUT,
        )
        try:
            sent = send_mail(
                subject,
                text_body,
                settings.GMAIL_SMTP_USER,
                [email],
                fail_silently=False,
                html_message=html_body,
                connection=connection,
            )
        except (OSError, SMTPException) as exc:
            error_code = (
                f", SMTP {exc.smtp_code}"
                if isinstance(exc, SMTPResponseException)
                else ""
            )
            raise EmailDeliveryError(
                f"Gmail SMTP delivery failed ({type(exc).__name__}{error_code})."
            ) from None
        if sent != 1:
            raise EmailDeliveryError("Gmail SMTP did not accept the reset email.")
        return
    if settings.EMAIL_PROVIDER != "brevo":
        raise EmailDeliveryError("EMAIL_PROVIDER must be 'console', 'gmail', or 'brevo'.")
    if not settings.BREVO_API_KEY or not settings.BREVO_SENDER_EMAIL:
        raise EmailDeliveryError("Brevo email settings are incomplete.")

    payload = {
        "sender": {"name": settings.BREVO_SENDER_NAME, "email": settings.BREVO_SENDER_EMAIL},
        "to": [{"email": email, "name": name}],
        "subject": subject,
        "textContent": text_body,
        "htmlContent": html_body,
    }
    request = Request(  # noqa: S310 - URL is the fixed HTTPS Brevo endpoint, never user supplied.
        BREVO_EMAIL_ENDPOINT,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "accept": "application/json",
            "api-key": settings.BREVO_API_KEY,
            "content-type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=settings.BREVO_API_TIMEOUT) as response:  # noqa: S310
            if not 200 <= response.status < 300:
                raise EmailDeliveryError(f"Brevo returned HTTP {response.status}.")
    except HTTPError as exc:
        try:
            response_data = json.loads(exc.read().decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            response_data = {}

        details = []
        if isinstance(response_data, dict):
            for key in ("code", "message"):
                value = response_data.get(key)
                if isinstance(value, str) and value.strip():
                    details.append(" ".join(value.split())[:200])
        detail = f" ({'; '.join(details)})" if details else ""
        raise EmailDeliveryError(f"Brevo returned HTTP {exc.code}{detail}.") from None
    except (TimeoutError, URLError):
        raise EmailDeliveryError("Brevo request failed because of a network error or timeout.") from None
