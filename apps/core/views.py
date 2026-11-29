"""Liveness and readiness probes. Unauthenticated; responses never expose internals or error text."""

from __future__ import annotations

import logging
import uuid

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

logger = logging.getLogger(__name__)


def _check_db() -> bool:
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        return True
    except Exception:
        logger.exception("health: database check failed")
        return False


def _check_cache() -> bool:
    try:
        key = f"healthz:{uuid.uuid4().hex}"
        cache.set(key, "1", timeout=5)
        ok = cache.get(key) == "1"
        cache.delete(key)
        return ok
    except Exception:
        logger.exception("health: cache check failed")
        return False


def _check_migrations() -> bool:
    try:
        executor = MigrationExecutor(connection)
        return not executor.migration_plan(executor.loader.graph.leaf_nodes())
    except Exception:
        logger.exception("health: migration check failed")
        return False


def _check_provider() -> str:
    """Return unconfigured until a real provider health probe is implemented."""
    return "unconfigured"


def _respond(checks: dict) -> JsonResponse:
    healthy = all(v in (True, "skipped") for v in checks.values())
    body = {
        "status": "ok" if healthy else "unavailable",
        "checks": {
            key: "ok" if value is True else value if value in ("skipped", "unconfigured") else "fail"
            for key, value in checks.items()
        },
    }
    return JsonResponse(body, status=200 if healthy else 503)


@never_cache
@require_GET
def healthz(request):
    """Liveness: fast; DB + cache only."""
    return _respond({"database": _check_db(), "cache": _check_cache()})


@never_cache
@require_GET
def readyz(request):
    """Readiness: DB, migrations applied, cache/Redis, optional provider flag."""
    checks = {"database": _check_db()}
    checks["migrations"] = _check_migrations() if checks["database"] else False
    checks["cache"] = _check_cache()
    checks["provider"] = _check_provider() if getattr(settings, "READYZ_CHECK_PROVIDER", False) else "skipped"
    return _respond(checks)
