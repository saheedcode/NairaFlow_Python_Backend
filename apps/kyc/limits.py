"""LimitService (Part 21): enforce tier + rule limits inside the SAME transaction as the ledger post.

    with transaction.atomic():
        LimitService.check(user, total_kobo, "debit", transaction_type="transfer_out")
        LedgerService.post(...)

How parallel requests are kept from bypassing limits: check() takes a row lock on the user's KYCProfile
(SELECT ... FOR UPDATE) and holds it until the surrounding transaction commits. A second request for the same
user waits there, then reads the first request's committed effects. The lock is on the profile, NOT on the
ledger Account, so it cannot invert lock order against LedgerService (which locks accounts in pk order) or
against the auto-reversal job.

This relies on READ COMMITTED (Django's MySQL default): the reads after the lock must see rows committed by the
request that just released it. A system check warns if the database is configured otherwise (kyc.W001).

NOT limited: reversals and refunds. Returning money to a customer must never be blocked, so those paths do not call
check(). Callers pass the full amount that will leave the wallet (principal + fee + VAT) for debits.
"""

from __future__ import annotations

from typing import Optional

from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.utils import timezone

from apps.ledger.models import JournalLine
from apps.payments.services import get_limit_rule, get_system_setting
from apps.payments.pricing_math import require_kobo
from apps.wallets.formatting import lagos_day_bounds
from apps.wallets.models import Wallet
from apps.wallets.services import daily_outflow_kobo, ensure_wallet

from .limits_math import (
    CREDIT,
    DEBIT,
    LimitDecision,
    evaluate_credit,
    evaluate_debit,
    merge_limits,
    normalize_direction,
)
from .models import OVER_MAX_BALANCE_POLICY, KYCProfile
from .services import ensure_kyc_profile, tier_row

VALID_POLICIES = {"reject", "hold"}


def _require_atomic():
    if not transaction.get_connection().in_atomic_block:
        raise ImproperlyConfigured(
            "LimitService.check() must run inside transaction.atomic(): its row lock only lasts until commit, "
            "so outside a transaction it would protect nothing."
        )


def _lock_profiles(users) -> dict:
    """Lock each user's KYCProfile in a fixed order (by user pk) so two P2P transfers cannot deadlock."""
    ordered = sorted({u.pk: u for u in users}.values(), key=lambda u: str(u.pk))
    locked = {}
    for user in ordered:
        qs = KYCProfile.objects.select_for_update(of=("self",))
        profile = qs.filter(user=user).first()
        if profile is None:
            ensure_kyc_profile(user)
            profile = qs.get(user=user)
        locked[user.pk] = profile
    return locked


def _wallet_of(user) -> Wallet:
    wallet = Wallet.objects.select_related("ledger_account").filter(user=user).first()
    return wallet or ensure_wallet(user)


def _daily_debit_count(wallet: Wallet, now) -> int:
    start, end = lagos_day_bounds(now)
    lines = JournalLine.objects.filter(account_id=wallet.ledger_account_id, created_at__gte=start, created_at__lt=end)
    out = lines.filter(direction="debit").count()
    back = lines.filter(direction="credit", entry__reverses__isnull=False).count()
    return max(0, out - back)


def _credit_policy(override: Optional[str]) -> str:
    policy = override or get_system_setting(OVER_MAX_BALANCE_POLICY, "reject")
    return policy if policy in VALID_POLICIES else "reject"


def _evaluate(profile, wallet, amount, direction, transaction_type, channel, now, credit_policy) -> LimitDecision:
    rule = get_limit_rule(transaction_type, channel, at=now) if transaction_type else None
    limits = merge_limits(tier_row(profile.current_tier_id), rule)
    if direction == DEBIT:
        outflow = daily_outflow_kobo(wallet, now)  # net of same-day reversals; pending debits are already in the ledger
        count = _daily_debit_count(wallet, now) if limits.daily_count_max is not None else 0
        return evaluate_debit(limits, amount, outflow, count)
    return evaluate_credit(limits, amount, wallet.ledger_account.cached_balance, _credit_policy(credit_policy))


class LimitService:
    @staticmethod
    def check(
        user, amount: int, direction: str, *, transaction_type: Optional[str] = None,
        channel: Optional[str] = None, now=None, credit_policy: Optional[str] = None,
    ) -> LimitDecision:
        """Raise a LimitExceeded subclass, or return a LimitDecision (action "allow", or "hold" for a credit
        over the max balance when the configured policy is "hold")."""
        _require_atomic()
        amount = require_kobo(amount)
        direction = normalize_direction(direction)
        now = now or timezone.now()
        profile = _lock_profiles([user])[user.pk]
        return _evaluate(profile, _wallet_of(user), amount, direction, transaction_type, channel, now, credit_policy)

    @staticmethod
    def check_p2p(sender, receiver, amount: int, *, now=None) -> tuple[LimitDecision, LimitDecision]:
        """Sender's daily/per-transaction limits AND receiver's max balance, with both profiles locked in a fixed
        order. A P2P credit over the receiver's max balance is always REJECTED (never held): the sender is
        asking for an instant transfer, not a deposit."""
        _require_atomic()
        amount = require_kobo(amount)
        now = now or timezone.now()
        locked = _lock_profiles([sender, receiver])
        out = _evaluate(locked[sender.pk], _wallet_of(sender), amount, DEBIT, "p2p", None, now, None)
        into = _evaluate(locked[receiver.pk], _wallet_of(receiver), amount, CREDIT, "p2p", None, now, "reject")
        return out, into
