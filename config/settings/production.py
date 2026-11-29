"""Production settings. Fails fast at startup if configuration is incomplete or unsafe."""

import os

from .env_validation import assert_production_env

assert_production_env(os.environ)  # raises MissingEnvironment listing every problem; runs before anything else

from .base import *  # noqa: E402,F401,F403
from .base import env  # noqa: E402

DEBUG = False
EMAIL_PROVIDER = env.str("EMAIL_PROVIDER", "brevo").lower()

SECRET_KEY = env.str("SECRET_KEY")
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS")
CORS_ALLOWED_ORIGINS = env.list("CORS_ALLOWED_ORIGINS")
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS")
FRONTEND_URL = env.str("FRONTEND_URL")

# --- HTTPS / cookies / headers ---------------------------------------------------------------------------------
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")  # only safe behind a proxy that sets/strips this header
SECURE_SSL_REDIRECT = env.bool("SECURE_SSL_REDIRECT", True)
SECURE_REDIRECT_EXEMPT = [r"^healthz/$", r"^readyz/$"]  # container/load-balancer probes use plain HTTP
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
CSRF_COOKIE_HTTPONLY = False  # the SPA must be able to read it if CSRF-protected endpoints are used
SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", 31536000)
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = env.bool("SECURE_HSTS_PRELOAD", False)  # opt in only once every subdomain is HTTPS
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"

# Mock providers must never run in production (enforced again by the provider factory in Part 12).
if os.environ.get("PAYMENT_PROVIDER", "").lower() == "mock":
    from .env_validation import MissingEnvironment

    raise MissingEnvironment("PAYMENT_PROVIDER=mock is not allowed in production")
