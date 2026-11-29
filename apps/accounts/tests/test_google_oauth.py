from unittest.mock import patch

import pytest
from django.test import override_settings

from apps.accounts.google_oauth import InvalidGoogleToken, verify_google_id_token


def test_google_id_token_verification_uses_configured_audience():
    claims = {
        "sub": "google-sub-123",
        "email": " User@Example.com ",
        "email_verified": True,
        "name": "Google User",
    }
    with (
        override_settings(GOOGLE_CLIENT_ID="web-client-id"),
        patch("apps.accounts.google_oauth.id_token.verify_oauth2_token", return_value=claims) as verify,
    ):
        identity = verify_google_id_token("id-token")

    assert identity == {"sub": "google-sub-123", "email": "user@example.com", "full_name": "Google User"}
    assert verify.call_args.args[0] == "id-token"
    assert verify.call_args.kwargs["audience"] == "web-client-id"


def test_google_id_token_rejects_unverified_email():
    claims = {"sub": "google-sub-123", "email": "user@example.com", "email_verified": False}
    with (
        override_settings(GOOGLE_CLIENT_ID="web-client-id"),
        patch("apps.accounts.google_oauth.id_token.verify_oauth2_token", return_value=claims),
    ):
        with pytest.raises(InvalidGoogleToken):
            verify_google_id_token("id-token")
