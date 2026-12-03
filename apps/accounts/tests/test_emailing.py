import json
from io import BytesIO
from smtplib import SMTPAuthenticationError
from unittest.mock import patch
from urllib.error import HTTPError

import pytest
from django.test import override_settings

from apps.accounts.emailing import EmailDeliveryError, send_password_reset_email


class FakeResponse:
    status = 201

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False


@override_settings(
    EMAIL_PROVIDER="brevo",
    BREVO_API_KEY="test-api-key",
    BREVO_SENDER_EMAIL="no-reply@example.test",
    BREVO_SENDER_NAME="NairaFlow",
    BREVO_API_TIMEOUT=10,
    FRONTEND_URL="https://app.example.test/",
)
def test_password_reset_email_sends_brevo_api_payload():
    with patch("apps.accounts.emailing.urlopen", return_value=FakeResponse()) as urlopen:
        send_password_reset_email(
            email="user@example.test",
            name="Example User",
            uid="MQ",
            token="reset-token",
        )

    request = urlopen.call_args.args[0]
    payload = json.loads(request.data)
    assert request.full_url == "https://api.brevo.com/v3/smtp/email"
    assert request.get_header("Api-key") == "test-api-key"
    assert payload["sender"] == {"name": "NairaFlow", "email": "no-reply@example.test"}
    assert payload["to"] == [{"email": "user@example.test", "name": "Example User"}]
    assert "https://app.example.test/reset-password?uid=MQ&token=reset-token" in payload["textContent"]
    assert "Reset your password" in payload["htmlContent"]
    assert "expires in one hour" in payload["htmlContent"]


@override_settings(
    EMAIL_PROVIDER="brevo",
    BREVO_API_KEY="",
    BREVO_SENDER_EMAIL="no-reply@example.test",
)
def test_password_reset_email_fails_explicitly_when_brevo_is_not_configured():
    with pytest.raises(EmailDeliveryError, match="settings are incomplete"):
        send_password_reset_email(
            email="user@example.test",
            name="Example User",
            uid="MQ",
            token="reset-token",
        )


@override_settings(
    EMAIL_PROVIDER="brevo",
    BREVO_API_KEY="test-api-key",
    BREVO_SENDER_EMAIL="no-reply@example.test",
)
def test_password_reset_email_includes_brevo_error_details():
    error = HTTPError(
        "https://api.brevo.com/v3/smtp/email",
        400,
        "Bad Request",
        hdrs=None,
        fp=BytesIO(b'{"code":"invalid_parameter","message":"Sender is not verified"}'),
    )
    with patch("apps.accounts.emailing.urlopen", side_effect=error):
        with pytest.raises(
            EmailDeliveryError,
            match="Brevo returned HTTP 400 \\(invalid_parameter; Sender is not verified\\)",
        ):
            send_password_reset_email(
                email="user@example.test",
                name="Example User",
                uid="MQ",
                token="reset-token",
            )


@override_settings(
    EMAIL_PROVIDER="gmail",
    GMAIL_SMTP_USER="sender@gmail.com",
    GMAIL_APP_PASSWORD="abcd efgh ijkl mnop",
    GMAIL_SMTP_TIMEOUT=10,
    FRONTEND_URL="https://app.example.test",
)
def test_password_reset_email_sends_through_gmail_smtp():
    with (
        patch("apps.accounts.emailing.get_connection", return_value="smtp-connection") as get_connection,
        patch("apps.accounts.emailing.send_mail", return_value=1) as send_mail,
    ):
        send_password_reset_email(
            email="user@example.test",
            name="Example User",
            uid="MQ",
            token="reset-token",
        )

    get_connection.assert_called_once_with(
        "django.core.mail.backends.smtp.EmailBackend",
        fail_silently=False,
        host="smtp.gmail.com",
        port=587,
        username="sender@gmail.com",
        password="abcdefghijklmnop",
        use_tls=True,
        timeout=10,
    )
    assert send_mail.call_args.kwargs["connection"] == "smtp-connection"
    assert send_mail.call_args.args[2] == "sender@gmail.com"
    assert send_mail.call_args.args[3] == ["user@example.test"]


@override_settings(
    EMAIL_PROVIDER="gmail",
    GMAIL_SMTP_USER="sender@gmail.com",
    GMAIL_APP_PASSWORD="test-app-password",
    FRONTEND_URL="https://app.example.test",
)
def test_password_reset_email_reports_gmail_smtp_auth_failure_without_secret():
    with (
        patch("apps.accounts.emailing.get_connection", return_value="smtp-connection"),
        patch(
            "apps.accounts.emailing.send_mail",
            side_effect=SMTPAuthenticationError(535, b"Authentication failed"),
        ),
    ):
        with pytest.raises(EmailDeliveryError, match="SMTPAuthenticationError, SMTP 535"):
            send_password_reset_email(
                email="user@example.test",
                name="Example User",
                uid="MQ",
                token="reset-token",
            )
