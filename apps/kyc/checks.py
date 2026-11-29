from django.conf import settings
from django.core.checks import Tags, Warning, register


def isolation_level_from_options(options) -> str:
    """Django's MySQL backend defaults to READ COMMITTED when OPTIONS has no isolation_level."""
    return str((options or {}).get("isolation_level") or "read committed").lower().replace("_", " ")


@register(Tags.database)
def check_isolation_level(app_configs, **kwargs):
    db = settings.DATABASES.get("default", {})
    if "mysql" not in db.get("ENGINE", ""):
        return []
    level = isolation_level_from_options(db.get("OPTIONS"))
    if level == "read committed":
        return []
    return [
        Warning(
            f"MySQL isolation level is {level!r}.",
            hint="KYC limit enforcement (LimitService) assumes READ COMMITTED: under REPEATABLE READ a request that "
            "waited on the per-user lock can still read a stale snapshot and slip past a daily or balance limit.",
            id="kyc.W001",
        )
    ]
