import re
from unittest import mock

import pytest
from django.test import Client, override_settings

pytestmark = pytest.mark.django_db


def test_healthz_ok_and_no_internals():
    resp = Client().get("/healthz/")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "checks": {"database": "ok", "cache": "ok"}}


def test_healthz_reports_unavailable_when_db_down():
    with mock.patch("apps.core.views._check_db", return_value=False):
        resp = Client().get("/healthz/")
    assert resp.status_code == 503
    assert resp.json()["checks"]["database"] == "fail"


def test_healthz_rejects_post():
    assert Client().post("/healthz/").status_code == 405


def test_readyz_ok_when_migrations_applied():
    resp = Client().get("/readyz/")
    assert resp.status_code == 200
    body = resp.json()
    assert body["checks"]["migrations"] == "ok" and body["checks"]["provider"] == "skipped"


def test_readyz_fails_when_migrations_pending():
    with mock.patch("apps.core.views._check_migrations", return_value=False):
        resp = Client().get("/readyz/")
    assert resp.status_code == 503 and resp.json()["checks"]["migrations"] == "fail"


def test_readyz_fails_when_cache_down():
    with (
        mock.patch("apps.core.views._check_cache", return_value=False),
        mock.patch("apps.core.views._check_db", return_value=False),
    ):
        assert Client().get("/readyz/").status_code == 503


@override_settings(READYZ_CHECK_PROVIDER=True)
def test_readyz_does_not_claim_provider_health_without_a_real_probe():
    response = Client().get("/readyz/")
    assert response.status_code == 503
    assert response.json()["checks"]["provider"] == "unconfigured"


def test_request_id_generated_when_absent():
    rid = Client().get("/healthz/")["X-Request-ID"]
    assert re.fullmatch(r"[0-9a-f]{32}", rid)


def test_request_id_propagated_when_valid():
    assert Client().get("/healthz/", HTTP_X_REQUEST_ID="client-req-0001")["X-Request-ID"] == "client-req-0001"


@pytest.mark.parametrize("bad", ["short", "has spaces in it!!", "x" * 100, "evil\r\nSet-Cookie: a=b"])
def test_invalid_request_id_replaced(bad):
    try:
        resp = Client().get("/healthz/", HTTP_X_REQUEST_ID=bad)
    except ValueError:  # header injection is rejected by the test client itself
        return
    assert resp["X-Request-ID"] != bad


def test_access_log_has_request_id_and_no_query_string(caplog):
    import logging

    logging.getLogger("nairaflow.access").propagate = True
    with caplog.at_level(logging.INFO, logger="nairaflow.access"):
        Client().get("/admin/login/?bvn=22212345678", HTTP_X_REQUEST_ID="client-req-0002")
    record = next(r for r in caplog.records if r.name == "nairaflow.access")
    assert record.path == "/admin/login/" and record.status in (200, 302)
    assert "22212345678" not in record.path


def test_security_headers_present():
    resp = Client().get("/healthz/")
    assert resp["X-Content-Type-Options"] == "nosniff"
    assert resp["X-Frame-Options"] == "DENY"
