from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone

LAGOS = ZoneInfo("Africa/Lagos")


def lagos_midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=LAGOS)


def lagos_day_bounds(now: datetime) -> tuple[datetime, datetime]:
    if timezone.is_naive(now):
        now = timezone.make_aware(now, timezone=UTC)
    day = now.astimezone(LAGOS).date()
    start = lagos_midnight(day)
    return start, start + timedelta(days=1)


def format_naira(amount_kobo: int) -> str:
    if isinstance(amount_kobo, bool) or not isinstance(amount_kobo, int):
        raise TypeError("amount_kobo must be an integer")
    sign = "-" if amount_kobo < 0 else ""
    amount = abs(amount_kobo)
    return f"{sign}{amount // 100:,}.{amount % 100:02d}"
