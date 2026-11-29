"""Request-ID middleware: accept X-Request-ID, generate otherwise, echo it back, log one access line."""

from __future__ import annotations

import logging
import re
import time
import uuid

from .logging_utils import request_id_var

access_logger = logging.getLogger("nairaflow.access")
_VALID_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
HEADER = "X-Request-ID"


class RequestIDMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        incoming = request.headers.get(HEADER, "")
        request_id = incoming if _VALID_ID.match(incoming) else uuid.uuid4().hex  # never trust arbitrary header content
        request.request_id = request_id
        token = request_id_var.set(request_id)
        started = time.monotonic()
        status = 500
        try:
            response = self.get_response(request)
            status = response.status_code
            response[HEADER] = request_id
            return response
        finally:
            if not request.path.startswith(("/healthz", "/readyz")):  # keep probes out of the logs
                access_logger.info(
                    "request",
                    extra={
                        "method": request.method,
                        "path": request.path,  # no query string: it can carry PII
                        "status": status,
                        "duration_ms": round((time.monotonic() - started) * 1000, 1),
                    },
                )
            request_id_var.reset(token)
