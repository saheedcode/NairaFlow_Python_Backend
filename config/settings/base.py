"""Base settings shared by every environment. Environment-specific values come from env vars (django-environ)."""

from datetime import timedelta
from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env()
_env_file = BASE_DIR / ".env"
if _env_file.exists():  # local convenience only; production uses real environment variables
    environ.Env.read_env(str(_env_file))

DJANGO_ENV = env.str("DJANGO_ENV", "local")
DEBUG = False  # local.py turns it on explicitly; production never does
SECRET_KEY = env.str("SECRET_KEY", "")  # local.py supplies a dev key; production.py validates this is real

ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=[])
FRONTEND_URL = env.str("FRONTEND_URL", "http://localhost:3000")
EMAIL_PROVIDER = env.str("EMAIL_PROVIDER", "console").lower()
BREVO_API_KEY = env.str("BREVO_API_KEY", "")
BREVO_SENDER_EMAIL = env.str("BREVO_SENDER_EMAIL", "")
BREVO_SENDER_NAME = env.str("BREVO_SENDER_NAME", "NairaFlow")
BREVO_API_TIMEOUT = env.int("BREVO_API_TIMEOUT", 10)
GMAIL_SMTP_USER = env.str("GMAIL_SMTP_USER", "")
GMAIL_APP_PASSWORD = env.str("GMAIL_APP_PASSWORD", "")
GMAIL_SMTP_TIMEOUT = env.int("GMAIL_SMTP_TIMEOUT", 10)
GOOGLE_CLIENT_ID = env.str("GOOGLE_CLIENT_ID", "")

# --- Apps ------------------------------------------------------------------------------------------------------
DJANGO_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]
THIRD_PARTY_APPS = [
    "rest_framework",
    "rest_framework_simplejwt.token_blacklist",
    "drf_spectacular",
    "corsheaders",
]
# Order matters only for readability; apps depend on each other via imports, not install order.
LOCAL_APPS = [
    "apps.core",
    "apps.accounts",
    "apps.ledger",
    "apps.payments",
    "apps.wallets",
    "apps.kyc",
    "apps.payouts.apps.PayoutsConfig",
]
INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS
AUTH_USER_MODEL = "accounts.User"

MIDDLEWARE = [
    "apps.core.middleware.RequestIDMiddleware",  # first: every later log line carries the request id
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]

# --- Database: PostgreSQL or MySQL 8.0.16+ ----------------------------------------------------------------------
# Render normally supplies PostgreSQL. MySQL remains supported for existing deployments.
DATABASES = {"default": env.db("DATABASE_URL", default="mysql://nairaflow:nairaflow@127.0.0.1:3306/nairaflow")}
DATABASES["default"]["CONN_MAX_AGE"] = env.int("CONN_MAX_AGE", 60)
DATABASES["default"]["CONN_HEALTH_CHECKS"] = True
DATABASES["default"]["ATOMIC_REQUESTS"] = False

if DATABASES["default"]["ENGINE"] == "django.db.backends.mysql":
    DATABASES["default"]["OPTIONS"] = {
        "charset": "utf8mb4",
        "isolation_level": "read committed",
        "init_command": "SET sql_mode='STRICT_ALL_TABLES,NO_ENGINE_SUBSTITUTION'",
    }
    DATABASES["default"]["TEST"] = {"CHARSET": "utf8mb4", "COLLATION": "utf8mb4_unicode_ci"}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Cache / Redis -----------------------------------------------------------------------------------------------
REDIS_URL = env.str("REDIS_URL", "")
PAYSTACK_SECRET_KEY = env.str("PAYSTACK_SECRET_KEY", "")
PAYSTACK_WEBHOOK_SIGNING_KEYS = env.list("PAYSTACK_WEBHOOK_SIGNING_KEYS", default=[])
if REDIS_URL:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": REDIS_URL, "KEY_PREFIX": "nf"}}
else:  # local.py/test only; production.py refuses to start without REDIS_URL
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "nf-local"}}

# --- Background jobs: Celery + beat (broker = Redis). Decision recorded in docs/BACKGROUND-JOBS.md -----------------
CELERY_BROKER_URL = env.str("CELERY_BROKER_URL", REDIS_URL or "memory://")
CELERY_RESULT_BACKEND = None  # we store outcomes in the database, not Celery results
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_TIME_LIMIT = env.int("CELERY_TASK_TIME_LIMIT", 300)
CELERY_TIMEZONE = "UTC"
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
PASSWORD_RESET_TIMEOUT = env.int("PASSWORD_RESET_TIMEOUT", 3600)

# --- i18n / time -------------------------------------------------------------------------------------------------
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"  # stored in UTC; Africa/Lagos day boundaries are computed explicitly where business rules need them
USE_I18N = True
USE_TZ = True

# --- Static files (WhiteNoise) -----------------------------------------------------------------------------------
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

# --- DRF (error envelope, auth, pagination, throttling arrive in Parts 3-4) ----------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "bank_list": "60/minute",
        "bank_resolution": "10/hour",
        "payout_create": "5/hour",
        "admin_payout": "10/hour",
        "password_reset": "5/hour",
        "google_auth": "10/minute",
    },
}
SPECTACULAR_SETTINGS = {
    "TITLE": "NairaFlow API",
    "DESCRIPTION": "Versioned API for NairaFlow wallets, identity, and operations.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
}
SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=10),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=1),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "UPDATE_LAST_LOGIN": False,
}
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# --- CORS / CSRF: exact origins only -------------------------------------------------------------------------------
CORS_ALLOWED_ORIGINS = env.list("CORS_ALLOWED_ORIGINS", default=[])
CORS_ALLOW_CREDENTIALS = True  # refresh-token cookie (Part 4)
CORS_ALLOW_HEADERS = ["accept", "authorization", "content-type", "idempotency-key", "x-request-id"]
CORS_EXPOSE_HEADERS = ["x-request-id", "idempotent-replay", "retry-after"]
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])

# --- Security defaults (hardened further in production.py) ----------------------------------------------------------
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
READYZ_CHECK_PROVIDER = env.bool("READYZ_CHECK_PROVIDER", False)
API_DOCS_ENABLED = env.bool("API_DOCS_ENABLED", default=DJANGO_ENV != "production")

# --- Logging: structured JSON, request id, secret/PII scrubbing ---------------------------------------------------------
LOG_LEVEL = env.str("LOG_LEVEL", "INFO")
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {
        "request_id": {"()": "apps.core.logging_utils.RequestIDFilter"},
        "scrub": {"()": "apps.core.logging_utils.ScrubFilter"},
    },
    "formatters": {"json": {"()": "apps.core.logging_utils.JsonFormatter"}},
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "json", "filters": ["request_id", "scrub"]},
    },
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    "loggers": {
        "django.request": {"handlers": ["console"], "level": "WARNING", "propagate": False},
        "django.db.backends": {"handlers": ["console"], "level": "WARNING", "propagate": False},  # never log SQL params
        "nairaflow.access": {"handlers": ["console"], "level": "INFO", "propagate": False},
    },
}

# --- Sentry (optional) ---------------------------------------------------------------------------------------------
SENTRY_DSN = env.str("SENTRY_DSN", "").strip()
if SENTRY_DSN:
    import sentry_sdk

    sentry_sdk.init(
        dsn=SENTRY_DSN,
        environment=DJANGO_ENV,
        send_default_pii=False,  # never send user data/headers/cookies
        traces_sample_rate=env.float("SENTRY_TRACES_SAMPLE_RATE", 0.0),
    )
