import pytest
from django.conf import settings
from django.db import connection


def test_settings_declare_mysql_safety_options():
    db = settings.DATABASES["default"]
    assert db["ATOMIC_REQUESTS"] is False
    if "mysql" not in db["ENGINE"]:
        pytest.skip("MySQL-specific database settings")
    assert db["OPTIONS"]["isolation_level"] == "read committed"
    assert db["OPTIONS"]["charset"] == "utf8mb4"
    assert "STRICT_ALL_TABLES" in db["OPTIONS"]["init_command"]


@pytest.mark.django_db
def test_live_connection_is_read_committed_utf8mb4_strict():
    if "mysql" not in settings.DATABASES["default"]["ENGINE"]:
        pytest.skip("MySQL-specific live database settings")
    with connection.cursor() as c:
        c.execute("SELECT @@transaction_isolation, @@character_set_connection, @@sql_mode")
        isolation, charset, sql_mode = c.fetchone()
    assert isolation == "READ-COMMITTED"
    assert charset == "utf8mb4"
    assert "STRICT_ALL_TABLES" in sql_mode


def test_no_wildcard_origins_configured():
    assert not any("*" in o for o in settings.CORS_ALLOWED_ORIGINS + settings.CSRF_TRUSTED_ORIGINS)
