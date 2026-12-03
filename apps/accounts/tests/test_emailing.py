import json
from io import BytesIO
from urllib.error import HTTPError
from unittest.mock import patch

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
