import io
import json
import logging

import pytest

from apps.core.logging_utils import JsonFormatter, RequestIDFilter, ScrubFilter, request_id_var, scrub


@pytest.mark.parametrize(
    "raw, forbidden",
    [
        ("bvn=22212345678", "22212345678"),
        ("user NIN 12345678901 submitted", "12345678901"),
        ("account 0123456789 credited", "0123456789"),
        ("Authorization: Bearer abcdef1234567890abcdef", "abcdef1234567890abcdef"),
        ("token eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig123", "eyJhbGciOiJIUzI1NiJ9"),
        ('{"password": "Hunter2!x"}', "Hunter2!x"),
        ("using key sk_live_abcdef1234567890", "sk_live_abcdef1234567890"),
        ("refresh_token=abc123xyz", "abc123xyz"),
    ],
)
def test_scrub_removes_sensitive_values(raw, forbidden):
    assert forbidden not in scrub(raw)


def test_account_number_keeps_last_four_only():
    assert scrub("to 0123456789") == "to ******6789"


def test_ordinary_text_and_short_numbers_untouched():
    assert scrub("transfer of 5000 kobo for order 12345") == "transfer of 5000 kobo for order 12345"


def _logger(stream):
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RequestIDFilter())
    handler.addFilter(ScrubFilter())
    log = logging.getLogger("test.scrub")
    log.handlers = [handler]
    log.propagate = False
    log.setLevel(logging.INFO)
    return log


def test_json_log_line_has_request_id_and_is_scrubbed():
    stream = io.StringIO()
    token = request_id_var.set("req-12345678")
    try:
        _logger(stream).info("credit %s bvn=%s", "0123456789", "22212345678", extra={"api_key": "sk_test_abcdefgh123", "n": 3})
    finally:
        request_id_var.reset(token)
    line = json.loads(stream.getvalue())
    assert line["request_id"] == "req-12345678"
    assert "22212345678" not in stream.getvalue() and "0123456789" not in stream.getvalue()
    assert "sk_test_abcdefgh123" not in stream.getvalue()
    assert line["n"] == 3 and line["level"] == "INFO"


def test_exception_text_is_scrubbed():
    stream = io.StringIO()
    try:
        raise ValueError("bad bvn=22212345678")
    except ValueError:
        _logger(stream).exception("boom")
    assert "22212345678" not in stream.getvalue()
