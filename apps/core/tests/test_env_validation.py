import os
import subprocess
import sys
from pathlib import Path

import pytest

from config.settings.env_validation import (
    REQUIRED_PRODUCTION_VARS,
    MissingEnvironment,
    assert_production_env,
    validate_production_env,
)

BASE = Path(__file__).resolve().parents[3]

GOOD = {
    "SECRET_KEY": "x9Qm2" * 12,
    "DATABASE_URL": "mysql://u:p@db:3306/nf",
    "ALLOWED_HOSTS": "api.nairaflow.ng",
    "CORS_ALLOWED_ORIGINS": "https://app.nairaflow.ng",
    "CSRF_TRUSTED_ORIGINS": "https://app.nairaflow.ng",
    "FRONTEND_URL": "https://app.nairaflow.ng",
    "GOOGLE_CLIENT_ID": "test-client-id.apps.googleusercontent.com",
    "REDIS_URL": "redis://redis:6379/0",
    "BREVO_API_KEY": "test-key-not-a-real-secret",
    "BREVO_SENDER_EMAIL": "no-reply@nairaflow.ng",
    "EMAIL_PROVIDER": "brevo",
    "GMAIL_SMTP_USER": "",
    "GMAIL_APP_PASSWORD": "",
}


def test_good_env_is_valid():
    assert validate_production_env(GOOD) == []
    assert_production_env(GOOD)


@pytest.mark.parametrize("name", REQUIRED_PRODUCTION_VARS)
def test_each_missing_variable_is_reported(name):
    env = {k: v for k, v in GOOD.items() if k != name}
    problems = validate_production_env(env)
    assert any(name in p for p in problems)
    with pytest.raises(MissingEnvironment):
        assert_production_env(env)


def test_all_missing_vars_listed_in_one_error():
    with pytest.raises(MissingEnvironment) as exc:
        assert_production_env({})
    for name in REQUIRED_PRODUCTION_VARS:
        assert name in str(exc.value)


@pytest.mark.parametrize(
    "override",
    [
        {"ALLOWED_HOSTS": "*"},
        {"ALLOWED_HOSTS": "*.nairaflow.ng"},
        {"CORS_ALLOWED_ORIGINS": "https://*.nairaflow.ng"},
        {"CSRF_TRUSTED_ORIGINS": "http://app.nairaflow.ng"},
        {"CORS_ALLOWED_ORIGINS": "https://app.nairaflow.ng/"},
        {"FRONTEND_URL": "http://app.nairaflow.ng"},
        {"EMAIL_PROVIDER": "console"},
        {"EMAIL_PROVIDER": "unknown"},
        {"SECRET_KEY": "short"},
        {"SECRET_KEY": "django-insecure-" + "a" * 60},
        {"DEBUG": "true"},
    ],
)
def test_unsafe_values_rejected(override):
    assert validate_production_env({**GOOD, **override})


def test_error_message_never_contains_the_secret_value():
    msg = "\n".join(validate_production_env({**GOOD, "SECRET_KEY": "django-insecure-SUPERSECRETVALUE" + "a" * 40}))
    assert "SUPERSECRETVALUE" not in msg


def test_gmail_provider_requires_gmail_credentials_only():
    env = {
        key: value
        for key, value in GOOD.items()
        if key not in {"BREVO_API_KEY", "BREVO_SENDER_EMAIL"}
    }
    env.update(
        {
            "EMAIL_PROVIDER": "gmail",
            "GMAIL_SMTP_USER": "sender@gmail.com",
            "GMAIL_APP_PASSWORD": "test-app-password",
        }
    )
    assert validate_production_env(env) == []


def test_gmail_provider_reports_missing_credentials():
    env = {
        key: value
        for key, value in GOOD.items()
        if key not in {"BREVO_API_KEY", "BREVO_SENDER_EMAIL"}
    }
    env["EMAIL_PROVIDER"] = "gmail"
    problems = validate_production_env(env)
    assert any("GMAIL_SMTP_USER" in problem for problem in problems)
    assert any("GMAIL_APP_PASSWORD" in problem for problem in problems)


def _run_production_import(env_extra):
    contaminated = {
        *REQUIRED_PRODUCTION_VARS,
        "BREVO_API_KEY",
        "BREVO_SENDER_EMAIL",
        "GMAIL_SMTP_USER",
        "GMAIL_APP_PASSWORD",
        "EMAIL_PROVIDER",
        "DEBUG",
        "DJANGO_DEBUG",
        "DJANGO_ENV",
        "PAYMENT_PROVIDER",
    }
    env = {k: v for k, v in os.environ.items() if k not in contaminated}
    env.update(env_extra)
    env["DJANGO_SETTINGS_MODULE"] = "config.settings.production"
    return subprocess.run(
        [sys.executable, "-c", "import config.settings.production"], cwd=BASE, env=env, capture_output=True, text=True
    )


def test_production_settings_fail_fast_without_variables():
    result = _run_production_import({})
    assert result.returncode != 0
    assert "MissingEnvironment" in result.stderr


def test_production_settings_load_with_valid_env():
    result = _run_production_import(GOOD)
    assert result.returncode == 0, result.stderr


def test_production_settings_load_with_valid_gmail_env():
    gmail_env = {
        key: value
        for key, value in GOOD.items()
        if key not in {"BREVO_API_KEY", "BREVO_SENDER_EMAIL"}
    }
    gmail_env.update(
        {
            "EMAIL_PROVIDER": "gmail",
            "GMAIL_SMTP_USER": "sender@gmail.com",
            "GMAIL_APP_PASSWORD": "test-app-password",
        }
    )
    result = _run_production_import(gmail_env)
    assert result.returncode == 0, result.stderr


def test_production_refuses_mock_provider():
    result = _run_production_import({**GOOD, "PAYMENT_PROVIDER": "mock"})
    assert result.returncode != 0
