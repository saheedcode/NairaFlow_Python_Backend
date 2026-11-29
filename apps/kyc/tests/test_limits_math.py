"""Part 21 pure limit logic: no database."""

import pytest

from apps.kyc.errors import (
    BelowMinimumAmount,
    DailyCountExceeded,
    DailyLimitExceeded,
    MaxBalanceExceeded,
    PerTransactionLimitExceeded,
)
from apps.kyc.limits_math import (
    EffectiveLimits,
    evaluate_credit,
    evaluate_debit,
    merge_limits,
    normalize_direction,
)

N = 100  # kobo per naira
TIER1 = {"level": 1, "daily_limit": 50_000 * N, "max_balance": 300_000 * N, "per_transaction_limit": None}
TIER2 = {"level": 2, "daily_limit": 200_000 * N, "max_balance": 500_000 * N, "per_transaction_limit": None}
TIER3 = {"level": 3, "daily_limit": None, "max_balance": None, "per_transaction_limit": None}


def test_daily_limit_boundary_is_exact():
    limits = merge_limits(TIER1, None)
    d = evaluate_debit(limits, 50_000 * N, 0, 0)  # exactly the limit: allowed
    assert d.remaining_daily_limit == 0
    with pytest.raises(DailyLimitExceeded) as e:
        evaluate_debit(limits, 1, 50_000 * N, 0)  # one kobo over: refused
    assert e.value.extra == {"limit_kobo": 5_000_000, "remaining_kobo": 0}
    with pytest.raises(DailyLimitExceeded):
        evaluate_debit(limits, 20_001 * N, 30_000 * N, 0)
    assert evaluate_debit(limits, 20_000 * N, 30_000 * N, 0).remaining_daily_limit == 0


def test_tier_2_and_3_limits():
    assert evaluate_debit(merge_limits(TIER2, None), 200_000 * N, 0, 0).action == "allow"
    with pytest.raises(DailyLimitExceeded):
        evaluate_debit(merge_limits(TIER2, None), 200_000 * N + 1, 0, 0)
    d = evaluate_debit(merge_limits(TIER3, None), 10**13, 10**13, 0)  # unlimited
    assert d.remaining_daily_limit is None


def test_max_balance_boundary_is_exact():
    limits = merge_limits(TIER1, None)
    assert evaluate_credit(limits, 300_000 * N, 0).action == "allow"  # lands exactly on the cap
    with pytest.raises(MaxBalanceExceeded) as e:
        evaluate_credit(limits, 1, 300_000 * N)
    assert e.value.extra["room_kobo"] == 0
    with pytest.raises(MaxBalanceExceeded) as e:
        evaluate_credit(limits, 100 * N, 299_950 * N)
    assert e.value.extra["room_kobo"] == 50 * N
    assert evaluate_credit(merge_limits(TIER3, None), 10**13, 10**13).action == "allow"


def test_hold_policy_returns_a_hold_decision_instead_of_raising():
    d = evaluate_credit(merge_limits(TIER1, None), 1, 300_000 * N, policy="hold")
    assert d.hold and d.reason == "max_balance_exceeded"
    assert not evaluate_credit(merge_limits(TIER1, None), 1, 0, policy="hold").hold  # under the cap: plain allow


def test_tightest_of_tier_and_rule_wins_per_field():
    rule = {"per_transaction_max": 10_000 * N, "daily_total_max": 20_000 * N, "min_amount": 100, "daily_count_max": 2}
    limits = merge_limits(TIER1, rule)
    assert limits.daily_limit == 20_000 * N  # rule is tighter than the tier's 50,000
    assert merge_limits(TIER1, {"daily_total_max": 90_000 * N}).daily_limit == 50_000 * N  # tier is tighter
    assert merge_limits(TIER3, rule).daily_limit == 20_000 * N  # unlimited tier + rule = the rule
    assert merge_limits(TIER3, None).daily_limit is None


def test_per_transaction_minimum_and_count_rules():
    limits = EffectiveLimits(tier=1, per_transaction=10_000, min_amount=100, daily_count_max=2)
    assert evaluate_debit(limits, 10_000, 0, 0).action == "allow"
    with pytest.raises(PerTransactionLimitExceeded):
        evaluate_debit(limits, 10_001, 0, 0)
    with pytest.raises(BelowMinimumAmount):
        evaluate_debit(limits, 99, 0, 0)
    assert evaluate_debit(limits, 500, 0, 1).action == "allow"  # 2nd of 2
    with pytest.raises(DailyCountExceeded):
        evaluate_debit(limits, 500, 0, 2)  # would be the 3rd
    with pytest.raises(PerTransactionLimitExceeded):
        evaluate_credit(limits, 10_001, 0)  # per-transaction caps apply to credits too


def test_direction_aliases():
    assert normalize_direction("OUT") == normalize_direction("debit") == "debit"
    assert normalize_direction("in") == normalize_direction("credit") == "credit"
    with pytest.raises(ValueError):
        normalize_direction("sideways")


def test_errors_are_403_with_stable_codes():
    with pytest.raises(DailyLimitExceeded) as e:
        evaluate_debit(merge_limits(TIER1, None), 1, 50_000 * N, 0)
    assert e.value.status_code == 403 and e.value.default_code == "daily_limit_exceeded"
