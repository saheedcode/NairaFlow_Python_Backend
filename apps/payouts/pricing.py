from decimal import ROUND_CEILING, Decimal

from django.db.models import Q
from django.utils import timezone

from apps.payments.models import FeeRule

from .exceptions import PayoutConfigurationError


def calculate_payout_fee(amount_kobo: int, transaction_type: str) -> int:
    now = timezone.now()
    rules = FeeRule.objects.select_for_update().filter(
        transaction_type=transaction_type,
        is_active=True,
    )
    candidates = list(
        rules.filter(Q(channel="bank") | Q(channel=""))
        .filter(Q(starts_at__isnull=True) | Q(starts_at__lte=now))
        .filter(Q(ends_at__isnull=True) | Q(ends_at__gt=now))
        .order_by("id")
    )
    candidates.sort(key=lambda item: (-item.priority, item.channel == "", item.pk))
    rule = candidates[0] if candidates else None
    if rule is None:
        raise PayoutConfigurationError(f"A {transaction_type} bank fee rule must be configured before payouts are enabled.")

    rate_fee = int(
        (Decimal(amount_kobo) * Decimal(rule.rate_bps) / Decimal(10_000)).quantize(Decimal("1"), rounding=ROUND_CEILING)
    )
    base_fee = rule.flat_fee_kobo + rate_fee
    if rule.minimum_fee_kobo is not None:
        base_fee = max(base_fee, rule.minimum_fee_kobo)
    if rule.maximum_fee_kobo is not None:
        base_fee = min(base_fee, rule.maximum_fee_kobo)
    vat = int((Decimal(base_fee) * Decimal(rule.vat_bps) / Decimal(10_000)).quantize(Decimal("1"), rounding=ROUND_CEILING))
    return base_fee + vat
