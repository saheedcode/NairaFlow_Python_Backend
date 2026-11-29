"""Pure limit evaluation (Part 21): no Django, no I/O. All amounts are integer kobo; None = unlimited / unset.

Precedence: the TIGHTEST of the KYC tier limit and the Part 20 LimitRule wins, field by field.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional

from .errors import (
    BelowMinimumAmount,
    DailyCountExceeded,
    DailyLimitExceeded,
    MaxBalanceExceeded,
    PerTransactionLimitExceeded,
)

DEBIT = "debit"
CREDIT = "credit"
_DIRECTIONS = {"debit": DEBIT, "out": DEBIT, "credit": CREDIT, "in": CREDIT}


def normalize_direction(direction: str) -> str:
    try:
        return _DIRECTIONS[str(direction).lower()]
    except KeyError:
        raise ValueError(f"direction must be one of {sorted(_DIRECTIONS)}") from None


def _tightest(*values: Optional[int]) -> Optional[int]:
    present = [v for v in values if v is not None]
    return min(present) if present else None


@dataclass(frozen=True)
class EffectiveLimits:
    tier: Optional[int] = None
    daily_limit: Optional[int] = None
    max_balance: Optional[int] = None
    per_transaction: Optional[int] = None
    min_amount: Optional[int] = None
    daily_count_max: Optional[int] = None


def merge_limits(tier_row: Mapping, rule_row: Optional[Mapping]) -> EffectiveLimits:
    """Combine a KYCTier row with an optional LimitRule row (both as dicts)."""
    rule = rule_row or {}
    return EffectiveLimits(
        tier=tier_row["level"],
        daily_limit=_tightest(tier_row["daily_limit"], rule.get("daily_total_max")),
        max_balance=tier_row["max_balance"],
        per_transaction=_tightest(tier_row["per_transaction_limit"], rule.get("per_transaction_max")),
        min_amount=rule.get("min_amount"),
        daily_count_max=rule.get("daily_count_max"),
    )


@dataclass(frozen=True)
class LimitDecision:
    action: str  # "allow" or "hold"
    direction: str
    amount: int
    tier: Optional[int]
    daily_limit: Optional[int]
    remaining_daily_limit: Optional[int]  # after this transaction (debits); None = unlimited
    max_balance: Optional[int]
    reason: str = ""

    @property
    def hold(self) -> bool:
        return self.action == "hold"


def _common_checks(limits: EffectiveLimits, amount: int) -> None:
    if limits.min_amount is not None and amount < limits.min_amount:
        raise BelowMinimumAmount(extra={"minimum_kobo": limits.min_amount})
    if limits.per_transaction is not None and amount > limits.per_transaction:
        raise PerTransactionLimitExceeded(extra={"limit_kobo": limits.per_transaction})


def evaluate_debit(limits: EffectiveLimits, amount: int, outflow_today: int, debits_today: int) -> LimitDecision:
    """outflow_today = money already out today (net of reversals); the check is outflow + amount <= daily limit."""
    _common_checks(limits, amount)
    remaining = None
    if limits.daily_limit is not None:
        remaining = max(0, limits.daily_limit - outflow_today)
        if outflow_today + amount > limits.daily_limit:
            raise DailyLimitExceeded(extra={"limit_kobo": limits.daily_limit, "remaining_kobo": remaining})
        remaining -= amount
    if limits.daily_count_max is not None and debits_today + 1 > limits.daily_count_max:
        raise DailyCountExceeded(extra={"limit": limits.daily_count_max})
    return LimitDecision("allow", DEBIT, amount, limits.tier, limits.daily_limit, remaining, limits.max_balance)


def evaluate_credit(limits: EffectiveLimits, amount: int, balance: int, policy: str = "reject") -> LimitDecision:
    """balance + amount <= max_balance (equal is allowed). Over the cap: policy "reject" raises, "hold" returns
    action="hold" so the caller can park the money instead of crediting the wallet."""
    _common_checks(limits, amount)
    if limits.max_balance is not None and balance + amount > limits.max_balance:
        if policy == "hold":
            return LimitDecision(
                "hold", CREDIT, amount, limits.tier, limits.daily_limit, None, limits.max_balance,
                reason="max_balance_exceeded",
            )
        raise MaxBalanceExceeded(
            extra={"max_balance_kobo": limits.max_balance, "room_kobo": max(0, limits.max_balance - balance)}
        )
    return LimitDecision("allow", CREDIT, amount, limits.tier, limits.daily_limit, None, limits.max_balance)
