from django.utils import timezone

from .cache import cached_rows
from .models import LimitRule, SystemSetting


def get_limit_rule(transaction_type: str, channel: str | None = None, *, at=None):
    at = at or timezone.now()

    def load():
        return list(
            LimitRule.objects.filter(is_active=True)
            .filter(transaction_type=transaction_type)
            .values(
                "id",
                "transaction_type",
                "channel",
                "per_transaction_max",
                "daily_total_max",
                "min_amount",
                "daily_count_max",
                "priority",
                "starts_at",
                "ends_at",
            )
        )

    candidates = cached_rows(LimitRule.cache_group, load)
    matches = [
        row
        for row in candidates
        if (row["channel"] == (channel or "") or row["channel"] == "")
        and (row["starts_at"] is None or row["starts_at"] <= at)
        and (row["ends_at"] is None or row["ends_at"] > at)
    ]
    matches = [row for row in matches if row["transaction_type"] == transaction_type]
    matches.sort(key=lambda row: (-row["priority"], row["channel"] == "", row["id"]))
    return matches[0] if matches else None


def get_system_setting(key: str, default=None):
    rows = cached_rows(SystemSetting.cache_group, lambda: dict(SystemSetting.objects.values_list("key", "value")))
    return rows.get(key, default)
