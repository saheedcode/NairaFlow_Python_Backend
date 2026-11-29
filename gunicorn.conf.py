"""Gunicorn config (env-driven). Sizing guidance: workers ~= (2 x CPU) + 1; threads for I/O-bound provider calls."""

import multiprocessing
import os

bind = f"0.0.0.0:{os.environ.get('PORT', '8000')}"
workers = int(os.environ.get("WEB_CONCURRENCY", (multiprocessing.cpu_count() * 2) + 1))
threads = int(os.environ.get("GUNICORN_THREADS", "2"))
worker_class = "gthread"
timeout = int(os.environ.get("GUNICORN_TIMEOUT", "30"))
graceful_timeout = 30
keepalive = 5
max_requests = 1000  # recycle workers to bound memory growth
max_requests_jitter = 100
accesslog = None  # access lines come from RequestIDMiddleware (structured, scrubbed)
errorlog = "-"
forwarded_allow_ips = os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1")  # set to your proxy's IP(s)
