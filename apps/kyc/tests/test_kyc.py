"""Part 21: KYC tiers and limit enforcement. Run against MySQL 8.0.16+ (real row locks, CHECK constraints)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

import pytest
from django.contrib import admin
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.management import call_command
from django.db import connection, transaction
from django.test import RequestFactory
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.kyc import checks
from apps.kyc.admin import KYCTierAdmin
from apps.kyc.errors import (
    BelowMinimumAmount,
    DailyCountExceeded,
    DailyLimitExceeded,
    MaxBalanceExceeded,
    PerTransactionLimitExceeded,
)
from apps.kyc.limits import LimitService
from apps.kyc.models import OVER_MAX_BALANCE_POLICY, KYCProfile, KYCTier, KYCTierChange
from apps.kyc.services import KYCError, ensure_kyc_profile, get_limits_for_user, set_profile_tier
from apps.ledger.services import credit_customer_from_settlement, debit_customer_to_suspense, reverse_entry
from apps.payments.models import LimitRule, RuleChangeLog, SystemSetting
from apps.wallets.formatting import LAGOS, lagos_midnight
from apps.wallets.models import Wallet
from apps.wallets.services import daily_outflow_kobo

pytestmark = pytest.mark.django_db

PHONES = iter(f"0806{n:07d}" for n in range(1, 10_000))
N = 100  # kobo per naira


def make_user(role="customer"):
    n = next(PHONES)
    return User.objects.create_user(f"kyc{n}@example.com", "Str0ng!Passw0rd", phone=n, full_name="Test User", role=role)


def acct(user):
    return Wallet.objects.get(user=user).ledger_account


def fund(user, amount, ref):
    return credit_customer_from_settlement(acct(user), amount, reference=ref)


def spend(user, amount, ref):
    return debit_customer_to_suspense(acct(user), amount, reference=ref)


def staff_stub(role):
    return SimpleNamespace(pk=None, is_active=True, is_staff=True, role=role)


@pytest.fixture(autouse=True)
def locmem_cache(settings):
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "part21"}}
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def system(db):
    call_command("seed_system_accounts")


@pytest.fixture
def tiers(db):
    call_command("seed_rules")  # also seeds the KYC tiers (registered into SEEDERS)


@pytest.fixture
def user(tiers):
    return make_user()


@pytest.fixture
def client(user):
    c = APIClient()
    c.force_authenticate(user)
    return c


# --------------------------------------------------------------------------- tiers and profiles
def test_seed_creates_the_three_tiers_with_the_spec_limits_and_is_idempotent(tiers):
    rows = {t.level: t for t in KYCTier.objects.all()}
    assert (rows[1].daily_limit, rows[1].max_balance) == (5_000_000, 30_000_000)  # N50,000 / N300,000
    assert (rows[2].daily_limit, rows[2].max_balance) == (20_000_000, 50_000_000)  # N200,000 / N500,000
    assert (rows[3].daily_limit, rows[3].max_balance) == (None, None)  # unlimited
    KYCTier.objects.filter(level=1).update(daily_limit=1_000_000)  # an admin tunes tier 1
    call_command("seed_rules")
    assert KYCTier.objects.count() == 3
    assert KYCTier.objects.get(level=1).daily_limit == 1_000_000  # seed never overwrites


def test_a_new_customer_gets_a_tier_1_profile_even_on_an_unseeded_database(db):
    assert KYCTier.objects.count() == 0
    user = make_user()
    assert user.kyc_profile.current_tier.level == 1 and user.kyc_profile.status == "unverified"
    assert KYCTier.objects.count() == 3  # healed, so registration cannot fail for want of seed_rules


def test_staff_roles_get_no_profile_and_no_limits(tiers):
    staff = make_user(role="compliance")
    assert not KYCProfile.objects.filter(user=staff).exists()
    assert get_limits_for_user(staff).tier is None


def test_ensure_is_idempotent_and_backfill_heals_old_users(user):
    assert ensure_kyc_profile(user).pk == ensure_kyc_profile(user).pk
    KYCProfile.objects.filter(user=user).delete()
    call_command("backfill_kyc_profiles")
    assert KYCProfile.objects.filter(user=user).exists()


def test_invalid_tier_values_are_rejected(tiers):
    with pytest.raises(ValidationError):
        KYCTier.objects.create(level=9, name="x", daily_limit=-5)
    with pytest.raises(ValidationError):
        KYCTier.objects.create(level=9, name="x", requirements=["selfie_dance"])
    with pytest.raises(ValidationError):
        SystemSetting.objects.create(key=OVER_MAX_BALANCE_POLICY, value="maybe")


# --------------------------------------------------------------------------- exact limits
def test_daily_limit_is_enforced_to_the_kobo(user, system):
    fund(user, 20_000_000, "F1")
    assert LimitService.check(user, 5_000_000, "debit").remaining_daily_limit == 0  # exactly N50,000: allowed
    spend(user, 5_000_000, "S1")
    with pytest.raises(DailyLimitExceeded):
        LimitService.check(user, 1, "debit")  # one kobo more: refused


def test_pending_style_debits_count_because_they_are_already_in_the_ledger(user, system):
    fund(user, 20_000_000, "F1")
    spend(user, 3_000_000, "S1")  # money parked in suspense (pending transfer)
    with pytest.raises(DailyLimitExceeded):
        LimitService.check(user, 2_000_001, "debit")
    assert LimitService.check(user, 2_000_000, "debit").action == "allow"


def test_a_reversed_debit_gives_the_capacity_back(user, system):
    fund(user, 20_000_000, "F1")
    reverse_entry(spend(user, 5_000_000, "S1"))
    assert LimitService.check(user, 5_000_000, "debit").action == "allow"


def test_the_day_rolls_over_at_midnight_lagos_time(user, system):
    fund(user, 20_000_000, "F1")
    spend(user, 5_000_000, "S1")
    midnight = lagos_midnight(timezone.now().astimezone(LAGOS).date() + timedelta(days=1))
    with pytest.raises(DailyLimitExceeded):
        LimitService.check(user, 1, "debit", now=midnight - timedelta(microseconds=1))  # 23:59:59.999999
    assert LimitService.check(user, 5_000_000, "debit", now=midnight).action == "allow"  # 00:00:00 tomorrow


def test_max_balance_is_enforced_on_credits_to_the_kobo(user, system):
    fund(user, 29_000_000, "F1")
    assert LimitService.check(user, 1_000_000, "credit").action == "allow"  # lands exactly on N300,000
    with pytest.raises(MaxBalanceExceeded):
        LimitService.check(user, 1_000_001, "credit")


def test_over_max_balance_credit_can_be_held_instead_of_rejected(user, system):
    fund(user, 30_000_000, "F1")
    with pytest.raises(MaxBalanceExceeded):
        LimitService.check(user, 1, "credit")  # default policy: reject
    SystemSetting.objects.create(key=OVER_MAX_BALANCE_POLICY, value="hold")
    decision = LimitService.check(user, 1, "credit")
    assert decision.hold and decision.reason == "max_balance_exceeded"
    with pytest.raises(MaxBalanceExceeded):
        LimitService.check(user, 1, "credit", credit_policy="reject")  # a caller can force reject


def test_limit_rules_apply_and_the_tighter_limit_wins(user, system):
    fund(user, 20_000_000, "F1")
    LimitRule.objects.create(
        transaction_type="transfer_out", per_transaction_max=1_000_000, daily_total_max=2_000_000,
        min_amount=10_000, daily_count_max=2,
    )
    check = lambda amt, **kw: LimitService.check(user, amt, "debit", transaction_type="transfer_out", **kw)  # noqa: E731
    with pytest.raises(BelowMinimumAmount):
        check(9_999)
    with pytest.raises(PerTransactionLimitExceeded):
        check(1_000_001)
    spend(user, 1_000_000, "S1")
    spend(user, 900_000, "S2")
    with pytest.raises(DailyCountExceeded):  # a third transaction today
        check(10_000)
    LimitRule.objects.update(daily_count_max=None)
    with pytest.raises(DailyLimitExceeded):  # rule's N20,000/day is tighter than the tier's N50,000
        check(200_000)
    assert check(100_000).action == "allow"
    assert LimitService.check(user, 3_000_000, "debit", transaction_type="p2p").action == "allow"  # no p2p rule


def test_editing_a_tier_takes_effect_immediately_and_is_audited(user, system):
    fund(user, 20_000_000, "F1")
    assert LimitService.check(user, 2_000_000, "debit").action == "allow"  # warms the cache
    KYCTier.objects.filter(level=1).update(daily_limit=1_000_000)
    with pytest.raises(DailyLimitExceeded):
        LimitService.check(user, 2_000_000, "debit")
    log = RuleChangeLog.objects.filter(model_label="kyc.kyctier", action="update").first()
    assert log.old_value["daily_limit"] == 5_000_000 and log.new_value["daily_limit"] == 1_000_000


def test_only_the_admin_role_can_edit_tiers(tiers):
    model_admin = KYCTierAdmin(KYCTier, admin.site)
    for role, can_edit in {"admin": True, "compliance": False, "support": False}.items():
        request = RequestFactory().post("/admin/")
        request.user = staff_stub(role)
        assert model_admin.has_change_permission(request) is can_edit, role
        assert model_admin.has_view_permission(request) is True, role


def test_a_missing_profile_is_healed_by_the_check(user, system):
    KYCProfile.objects.filter(user=user).delete()
    assert LimitService.check(user, 1_000, "debit").tier == 1


# --------------------------------------------------------------------------- tier upgrades
def test_tier_upgrade_raises_the_limits_and_records_history(user, system):
    fund(user, 20_000_000, "F1")
    with pytest.raises(DailyLimitExceeded):
        LimitService.check(user, 15_000_000, "debit")
    boss = make_user(role="compliance")
    set_profile_tier(user, 2, reason="BVN verified", actor=boss)
    assert LimitService.check(user, 15_000_000, "debit").tier == 2
    assert get_limits_for_user(user).daily_limit == 20_000_000
    change = KYCTierChange.objects.get()
    assert (change.from_level, change.to_level, change.actor_id) == (1, 2, boss.pk)
    set_profile_tier(user, 2, reason="again")  # same tier: no-op
    assert KYCTierChange.objects.count() == 1


def test_downgrade_restores_the_tighter_limits(user, system):
    fund(user, 20_000_000, "F1")
    set_profile_tier(user, 2, reason="up")
    set_profile_tier(user, 1, reason="compliance downgrade")
    with pytest.raises(DailyLimitExceeded):
        LimitService.check(user, 15_000_000, "debit")


def test_tier_three_is_unlimited(user, system):
    set_profile_tier(user, 3, reason="approved")
    assert LimitService.check(user, 10**13, "debit").remaining_daily_limit is None
    assert LimitService.check(user, 10**13, "credit").action == "allow"


def test_tier_change_validation(user):
    with pytest.raises(KYCError):
        set_profile_tier(user, 1, reason=" ")
    with pytest.raises(KYCError):
        set_profile_tier(user, 7, reason="no such tier")
    KYCTier.objects.filter(level=2).update(is_active=False)
    with pytest.raises(KYCError):
        set_profile_tier(user, 2, reason="inactive tier")


def test_tier_history_is_append_only(user):
    set_profile_tier(user, 2, reason="x")
    change = KYCTierChange.objects.get()
    with pytest.raises(RuntimeError):
        change.delete()
    change.reason = "tampered"
    with pytest.raises(RuntimeError):
        change.save()


# --------------------------------------------------------------------------- P2P
def test_p2p_checks_the_senders_daily_limit_and_the_receivers_max_balance(user, system):
    receiver = make_user()
    fund(user, 20_000_000, "F1")
    fund(receiver, 29_500_000, "F2")
    with pytest.raises(MaxBalanceExceeded):
        LimitService.check_p2p(user, receiver, 1_000_000)  # receiver would pass N300,000
    set_profile_tier(receiver, 2, reason="upgraded")
    out, into = LimitService.check_p2p(user, receiver, 1_000_000)
    assert out.direction == "debit" and into.direction == "credit"
    with pytest.raises(DailyLimitExceeded):
        LimitService.check_p2p(user, receiver, 5_000_001)


def test_p2p_never_holds_even_if_the_policy_is_hold(user, system):
    SystemSetting.objects.create(key=OVER_MAX_BALANCE_POLICY, value="hold")
    receiver = make_user()
    fund(receiver, 30_000_000, "F2")
    with pytest.raises(MaxBalanceExceeded):
        LimitService.check_p2p(user, receiver, 1)


# --------------------------------------------------------------------------- GET /kyc/status/
def test_status_endpoint_shows_tier_limits_usage_and_what_is_needed_to_upgrade(client, user, system):
    fund(user, 20_000_000, "F1")
    spend(user, 1_500_000, "S1")
    body = client.get("/api/v1/kyc/status/").json()
    assert body["tier"] == 1 and body["status"] == "unverified"
    assert body["limits"]["daily_limit"] == {"kobo": 5_000_000, "naira": "50,000.00"}
    assert body["daily_outflow"]["kobo"] == 1_500_000 and body["remaining_daily_limit"]["kobo"] == 3_500_000
    assert body["next_tier"]["tier"] == 2 and body["next_tier"]["missing"] == ["bvn_or_nin"]
    assert body["next_tier"]["limits"]["daily_limit"]["naira"] == "200,000.00"


def test_status_marks_met_requirements_and_reaches_the_top(client, user):
    KYCProfile.objects.filter(user=user).update(bvn_verified=True)
    assert client.get("/api/v1/kyc/status/").json()["next_tier"]["missing"] == []
    set_profile_tier(user, 2, reason="x")
    nxt = client.get("/api/v1/kyc/status/").json()["next_tier"]
    assert nxt["tier"] == 3 and nxt["missing"] == ["address", "government_id", "compliance_approval"]
    set_profile_tier(user, 3, reason="x")
    top = client.get("/api/v1/kyc/status/").json()
    assert top["next_tier"] is None and top["limits"]["daily_limit"] is None and top["remaining_daily_limit"] is None


def test_status_requires_login_and_does_not_apply_to_staff(tiers):
    assert APIClient().get("/api/v1/kyc/status/").status_code == 401
    staff = APIClient()
    staff.force_authenticate(make_user(role="compliance"))
    assert staff.get("/api/v1/kyc/status/").status_code == 404


# --------------------------------------------------------------------------- system check
def test_isolation_level_warning():
    def run(options):
        fake = SimpleNamespace(DATABASES={"default": {"ENGINE": "django.db.backends.mysql", "OPTIONS": options}})
        with mock.patch.object(checks, "settings", fake):
            return checks.check_isolation_level(None)

    assert run({}) == [] and run({"isolation_level": "read committed"}) == []
    assert run({"isolation_level": "repeatable read"})[0].id == "kyc.W001"


# --------------------------------------------------------------------------- concurrency (real MySQL, real threads)
@pytest.mark.django_db(transaction=True)
def test_check_refuses_to_run_outside_a_transaction(tiers):
    user = make_user()
    with pytest.raises(ImproperlyConfigured):
        LimitService.check(user, 1, "debit")


@pytest.mark.django_db(transaction=True)
def test_parallel_debits_cannot_bypass_the_daily_limit(tiers, system):
    user = make_user()
    fund(user, 25_000_000, "F-CONC")  # N250,000 in the wallet; tier-1 daily limit is N50,000

    def attempt(i):
        try:
            with transaction.atomic():
                LimitService.check(user, 1_000_000, "debit")
                spend(user, 1_000_000, f"S-CONC-{i}")
            return "ok"
        except DailyLimitExceeded:
            return "limited"
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(attempt, range(10)))
    assert results.count("ok") == 5 and results.count("limited") == 5
    assert daily_outflow_kobo(Wallet.objects.get(user=user)) == 5_000_000  # never a kobo over


@pytest.mark.django_db(transaction=True)
def test_parallel_credits_cannot_bypass_the_max_balance(tiers, system):
    user = make_user()

    def attempt(i):
        try:
            with transaction.atomic():
                LimitService.check(user, 5_000_000, "credit")
                fund(user, 5_000_000, f"F-CONC-{i}")
            return "ok"
        except MaxBalanceExceeded:
            return "rejected"
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(attempt, range(10)))
    assert results.count("ok") == 6  # 6 x N50,000 = exactly the N300,000 cap
    assert Wallet.objects.get(user=user).balance == 30_000_000


@pytest.mark.django_db(transaction=True)
def test_opposite_direction_p2p_checks_do_not_deadlock(tiers, system):
    a, b = make_user(), make_user()

    def attempt(i):
        try:
            with transaction.atomic():
                LimitService.check_p2p(*((a, b) if i % 2 else (b, a)), 1_000)
            return "ok"
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=12) as pool:
        assert list(pool.map(attempt, range(24))) == ["ok"] * 24
