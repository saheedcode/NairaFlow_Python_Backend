"""Gunicorn config (env-driven). Sizing guidance: workers ~= (2 x CPU) + 1; threads for I/O-bound provider calls."""

import os


def _int_env(name: str, default: int) -> int:
    value = os.environ.get(name, "").strip()
    return int(value) if value else default


bind = f"0.0.0.0:{os.environ.get('PORT', '8000')}"
workers = _int_env("WEB_CONCURRENCY", 1)
threads = _int_env("GUNICORN_THREADS", 2)
worker_class = "gthread"
timeout = _int_env("GUNICORN_TIMEOUT", 30)
graceful_timeout = 30
keepalive = 5
max_requests = 1000  # recycle workers to bound memory growth
max_requests_jitter = 100
accesslog = None  # access lines come from RequestIDMiddleware (structured, scrubbed)
errorlog = "-"
forwarded_allow_ips = os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1")  # set to your proxy's IP(s)
