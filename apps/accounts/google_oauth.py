from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from google.auth.exceptions import GoogleAuthError, TransportError
from google.auth.transport.requests import Request
from google.oauth2 import id_token


class InvalidGoogleToken(Exception):
    pass


class GoogleVerificationUnavailable(Exception):
    pass


def verify_google_id_token(token: str) -> dict[str, str]:
    if not settings.GOOGLE_CLIENT_ID:
        raise GoogleVerificationUnavailable

    try:
        claims = id_token.verify_oauth2_token(token, Request(), audience=settings.GOOGLE_CLIENT_ID)
    except TransportError as exc:
        raise GoogleVerificationUnavailable from exc
    except GoogleAuthError as exc:
        raise GoogleVerificationUnavailable from exc
    except ValueError as exc:
        raise InvalidGoogleToken from exc

    subject = claims.get("sub")
    email = claims.get("email")
    if not isinstance(subject, str) or not subject or not isinstance(email, str):
        raise InvalidGoogleToken
    if claims.get("email_verified") is not True:
        raise InvalidGoogleToken

    email = email.strip().lower()
    try:
        validate_email(email)
    except ValidationError as exc:
        raise InvalidGoogleToken from exc

    name = claims.get("name")
    full_name = name.strip() if isinstance(name, str) else ""
    if not full_name:
        full_name = email.split("@", 1)[0]

    return {"sub": subject, "email": email, "full_name": full_name[:160]}
