"""Production environment validation. Pure Python (no Django import) so it can run before anything else.

One function lists every required variable; production settings call it first and fail fast.
"""

from __future__ import annotations

from collections.abc import Mapping

REQUIRED_PRODUCTION_VARS = (
    "SECRET_KEY",
    "DATABASE_URL",
    "ALLOWED_HOSTS",
    "CORS_ALLOWED_ORIGINS",
    "CSRF_TRUSTED_ORIGINS",
    "FRONTEND_URL",
    "GOOGLE_CLIENT_ID",
    "REDIS_URL",
)
ORIGIN_VARS = ("CORS_ALLOWED_ORIGINS", "CSRF_TRUSTED_ORIGINS")
MIN_SECRET_KEY_LENGTH = 50
INSECURE_SECRET_PREFIXES = ("django-insecure", "change-me", "changeme", "secret")


class MissingEnvironment(RuntimeError):
    """Raised at startup when production configuration is incomplete or unsafe."""


def _split(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def validate_production_env(env: Mapping[str, str]) -> list[str]:
    """Return a list of human-readable problems (empty list = valid). Never includes secret values."""
    problems: list[str] = []
    for name in REQUIRED_PRODUCTION_VARS:
        if not (env.get(name) or "").strip():
            problems.append(f"{name} is required in production but is missing or empty")

    secret = env.get("SECRET_KEY", "")
    if secret:
        if len(secret) < MIN_SECRET_KEY_LENGTH:
            problems.append(f"SECRET_KEY must be at least {MIN_SECRET_KEY_LENGTH} characters")
        if secret.lower().startswith(INSECURE_SECRET_PREFIXES):
            problems.append("SECRET_KEY looks like a placeholder; generate a real one")

    hosts = _split(env.get("ALLOWED_HOSTS", ""))
    if any(h == "*" or h.startswith("*") for h in hosts):
        problems.append("ALLOWED_HOSTS must list exact hosts (no wildcards)")

    for name in ORIGIN_VARS:
        for origin in _split(env.get(name, "")):
            if "*" in origin:
                problems.append(f"{name} must list exact origins (no wildcards): {origin}")
            elif not origin.startswith("https://"):
                problems.append(f"{name} entries must be https:// origins in production: {origin}")
            elif origin.rstrip("/") != origin or origin.count("/") > 2:
                problems.append(f"{name} entries must be bare origins (scheme://host[:port]): {origin}")

    frontend = (env.get("FRONTEND_URL") or "").strip()
    if frontend and not frontend.startswith("https://"):
        problems.append("FRONTEND_URL must be an https:// URL in production")

    email_provider = (env.get("EMAIL_PROVIDER") or "brevo").strip().lower()
    if email_provider == "brevo":
        for name in ("BREVO_API_KEY", "BREVO_SENDER_EMAIL"):
            if not (env.get(name) or "").strip():
                problems.append(f"{name} is required when EMAIL_PROVIDER=brevo")
    elif email_provider == "gmail":
        for name in ("GMAIL_SMTP_USER", "GMAIL_APP_PASSWORD"):
            if not (env.get(name) or "").strip():
                problems.append(f"{name} is required when EMAIL_PROVIDER=gmail")
    else:
        problems.append("EMAIL_PROVIDER must be 'brevo' or 'gmail' in production")

    if (env.get("DJANGO_DEBUG") or env.get("DEBUG") or "").strip().lower() in {"1", "true", "yes", "on"}:
        problems.append("DEBUG must be off in production")

    return problems


def assert_production_env(env: Mapping[str, str]) -> None:
    problems = validate_production_env(env)
    if problems:
        raise MissingEnvironment("Invalid production configuration:\n  - " + "\n  - ".join(problems))
