from unittest.mock import patch

import pytest
from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.core.cache import cache
from django.core.management import call_command
from django.test import override_settings
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from rest_framework.test import APIClient
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.models import User

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def use_local_cache():
    with override_settings(
        CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "auth-tests"}},
    ):
        cache.clear()
        yield


def test_registration_creates_customer_and_returns_short_lived_token_pair():
    response = APIClient().post(
        "/api/v1/auth/register/",
        {
            "email": "new@example.com",
            "phone": "08030000002",
            "full_name": "New Person",
            "password": "Str0ng!Passw0rd#1",
            "password_confirm": "Str0ng!Passw0rd#1",
            "role": "admin",
            "is_staff": True,
        },
        format="json",
    )

    assert response.status_code == 201, response.content
    user = User.objects.get(email="new@example.com")
    assert user.role == User.Role.CUSTOMER and not user.is_staff
    assert response.data["user"]["role"] == User.Role.CUSTOMER
    assert response.data["access"] and response.data["refresh"]


def test_registration_rejects_mismatched_passwords_without_creating_user():
    response = APIClient().post(
        "/api/v1/auth/register/",
        {
            "email": "mismatch@example.com",
            "phone": "08030000003",
            "full_name": "Mismatch",
            "password": "Str0ng!Passw0rd#1",
            "password_confirm": "different",
        },
        format="json",
    )

    assert response.status_code == 400
    assert not User.objects.filter(email="mismatch@example.com").exists()


def test_bootstrap_admin_creates_superuser_and_is_idempotent(monkeypatch):
    monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAIL", "bootstrap-admin@example.com")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_FULL_NAME", "Bootstrap Admin")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_PASSWORD", "Bootstrap!Passw0rd-927")

    call_command("bootstrap_admin")
    call_command("bootstrap_admin")

    user = User.objects.get(email="bootstrap-admin@example.com")
    assert user.is_superuser and user.is_staff
    assert user.role == User.Role.ADMIN
    assert user.check_password("Bootstrap!Passw0rd-927")


def test_bootstrap_admin_does_not_promote_existing_user(monkeypatch):
    existing = User.objects.create_user(
        "existing-bootstrap@example.com",
        "Strong!Passw0rd-987",
        full_name="Existing User",
    )
    monkeypatch.setenv("BOOTSTRAP_ADMIN_EMAIL", existing.email)
    monkeypatch.setenv("BOOTSTRAP_ADMIN_FULL_NAME", "Existing User")
    monkeypatch.setenv("BOOTSTRAP_ADMIN_PASSWORD", "Bootstrap!Passw0rd-927")

    call_command("bootstrap_admin")

    existing.refresh_from_db()
    assert not existing.is_superuser and not existing.is_staff
    assert existing.role == User.Role.CUSTOMER


def test_google_login_creates_customer_and_returns_tokens():
    identity = {"sub": "google-sub-123", "email": "google@example.com", "full_name": "Google User"}
    with (
        override_settings(GOOGLE_CLIENT_ID="web-client-id"),
        patch("apps.accounts.views.verify_google_id_token", return_value=identity),
    ):
        response = APIClient().post("/api/v1/auth/google/", {"id_token": "credential"}, format="json")

    assert response.status_code == 200, response.content
    user = User.objects.get(email="google@example.com")
    assert user.google_sub == "google-sub-123"
    assert user.role == User.Role.CUSTOMER
    assert not user.is_staff
    assert response.data["user"]["role"] == User.Role.CUSTOMER
    assert response.data["access"] and response.data["refresh"]


def test_google_login_links_verified_google_account_to_existing_email():
    user = User.objects.create_user(
        "linked@example.com",
        "Password!12345",
        phone="08030000009",
        full_name="Existing User",
    )
    identity = {"sub": "google-sub-456", "email": user.email, "full_name": "Google User"}

    with (
        override_settings(GOOGLE_CLIENT_ID="web-client-id"),
        patch("apps.accounts.views.verify_google_id_token", return_value=identity),
    ):
        response = APIClient().post("/api/v1/auth/google/", {"id_token": "credential"}, format="json")

    assert response.status_code == 200
    user.refresh_from_db()
    assert user.google_sub == "google-sub-456"
    assert user.check_password("Password!12345")


def test_google_login_rejects_an_email_already_linked_to_another_google_account():
    User.objects.create_user(
        "conflict@example.com",
        "Password!12345",
        phone="08030000010",
        full_name="Existing User",
        google_sub="different-google-sub",
    )
    identity = {"sub": "google-sub-789", "email": "conflict@example.com", "full_name": "Google User"}

    with (
        override_settings(GOOGLE_CLIENT_ID="web-client-id"),
        patch("apps.accounts.views.verify_google_id_token", return_value=identity),
    ):
        response = APIClient().post("/api/v1/auth/google/", {"id_token": "credential"}, format="json")

    assert response.status_code == 409
    assert "access" not in response.data


def test_google_login_rejects_invalid_id_token():
    from apps.accounts.google_oauth import InvalidGoogleToken

    with (
        override_settings(GOOGLE_CLIENT_ID="web-client-id"),
        patch("apps.accounts.views.verify_google_id_token", side_effect=InvalidGoogleToken),
    ):
        response = APIClient().post("/api/v1/auth/google/", {"id_token": "invalid"}, format="json")

    assert response.status_code == 401
    assert not User.objects.filter(email="invalid@example.com").exists()


def test_password_reset_request_is_generic_and_emails_existing_active_accounts():
    user = User.objects.create_user(
        "reset@example.com",
        "Str0ng!Passw0rd#1",
        phone="08030000006",
        full_name="Reset User",
    )
    with patch("apps.accounts.views.send_password_reset_email") as send_email:
        response = APIClient().post(
            "/api/v1/auth/password-reset/",
            {"email": user.email},
            format="json",
        )
        unknown_response = APIClient().post(
            "/api/v1/auth/password-reset/",
            {"email": "unknown@example.com"},
            format="json",
        )

    assert response.status_code == 202
    assert unknown_response.status_code == 202
    assert response.data == unknown_response.data
    send_email.assert_called_once()
    assert send_email.call_args.kwargs["email"] == user.email
    assert send_email.call_args.kwargs["uid"]
    assert send_email.call_args.kwargs["token"]


def test_password_reset_confirm_changes_password_and_blacklists_refresh_tokens():
    user = User.objects.create_user(
        "confirm-reset@example.com",
        "Old!Password123",
        phone="08030000007",
        full_name="Confirm Reset",
    )
    refresh = RefreshToken.for_user(user)
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)

    response = APIClient().post(
        "/api/v1/auth/password-reset/confirm/",
        {
            "uid": uid,
            "token": token,
            "password": "New!Password123",
            "password_confirm": "New!Password123",
        },
        format="json",
    )

    assert response.status_code == 200, response.content
    assert response.data["detail"] == "Password reset successful. You are now signed in."
    assert response.data["user"]["email"] == user.email
    assert response.data["access"] and response.data["refresh"]
    user.refresh_from_db()
    assert user.check_password("New!Password123")
    assert BlacklistedToken.objects.filter(token__user=user).exists()
    assert not default_token_generator.check_token(user, token)
    with pytest.raises(TokenError):
        RefreshToken(str(refresh))

    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {response.data['access']}")
    assert client.get("/api/v1/auth/me/").status_code == 200


def test_password_reset_confirm_rejects_mismatched_passwords():
    user = User.objects.create_user(
        "mismatch-reset@example.com",
        "Old!Password123",
        phone="08030000008",
        full_name="Mismatch Reset",
    )
    response = APIClient().post(
        "/api/v1/auth/password-reset/confirm/",
        {
            "uid": urlsafe_base64_encode(force_bytes(user.pk)),
            "token": default_token_generator.make_token(user),
            "password": "New!Password123",
            "password_confirm": "Other!Password123",
        },
        format="json",
    )

    assert response.status_code == 400
    user.refresh_from_db()
    assert user.check_password("Old!Password123")


def test_openapi_and_swagger_are_staff_only_when_enabled():
    if not settings.API_DOCS_ENABLED:
        pytest.skip("API documentation is disabled in this environment.")

    customer = User.objects.create_user(
        "docs-customer@example.com",
        "Str0ng!Passw0rd",
        phone="08030000004",
        full_name="Docs Customer",
    )
    client = APIClient()
    client.force_authenticate(customer)
    assert client.get("/api/schema/").status_code == 403

    admin = User.objects.create_user(
        "docs-admin@example.com",
        "Str0ng!Passw0rd",
        phone="08030000005",
        full_name="Docs Admin",
        role=User.Role.ADMIN,
        is_staff=True,
    )
    client.force_authenticate(admin)
    schema = client.get("/api/schema/")
    assert schema.status_code == 200
    assert b"/api/v1/auth/register/" in schema.content
    assert b"/api/v1/auth/google/" in schema.content
    assert client.get("/api/docs/").status_code == 200
