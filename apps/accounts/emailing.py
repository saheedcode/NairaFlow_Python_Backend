from __future__ import annotations

import json
from html import escape
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.mail import send_mail

BREVO_EMAIL_ENDPOINT = "https://api.brevo.com/v3/smtp/email"


class EmailDeliveryError(RuntimeError):
    pass


def send_password_reset_email(*, email: str, name: str, uid: str, token: str) -> None:
    reset_url = f"{settings.FRONTEND_URL.rstrip('/')}/reset-password?{urlencode({'uid': uid, 'token': token})}"
    subject = "Reset your NairaFlow password"
    text_body = (
        f"Hello {name},\n\nUse the link below to reset your NairaFlow password. "
        f"It expires in one hour and can only be used once.\n\n{reset_url}\n\n"
        "If you did not request this, you can ignore this email."
    )
    html_body = (
        f"<p>Hello {escape(name)},</p>"
        "<p>Use the link below to reset your NairaFlow password. "
        "It expires in one hour and can only be used once.</p>"
        f'<p><a href="{escape(reset_url, quote=True)}">Reset your password</a></p>'
        "<p>If you did not request this, you can ignore this email.</p>"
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
    if settings.EMAIL_PROVIDER != "brevo":
        raise EmailDeliveryError("EMAIL_PROVIDER must be either 'console' or 'brevo'.")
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
        raise EmailDeliveryError(f"Brevo returned HTTP {exc.code}.") from None
    except (TimeoutError, URLError):
        raise EmailDeliveryError("Brevo request failed because of a network error or timeout.") from None
