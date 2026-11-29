"""Part 19: wallets. Run against MySQL 8.0.16+."""

import csv
import io
from datetime import timedelta
from unittest import mock

import pytest
from django.core.management import call_command
from django.db import transaction
from django.db.models.signals import post_save
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.ledger.exceptions import AccountFrozenError
from apps.ledger.models import Account
from apps.ledger.services import (
    LedgerService,
    credit_customer_from_settlement,
    debit_customer_to_suspense,
    reverse_entry,
)
from apps.wallets import receivers
from apps.wallets.formatting import LAGOS
from apps.wallets.models import Wallet, WalletStatusEvent
from apps.wallets.services import (
    WalletLimits,
    WalletStateError,
    daily_outflow_kobo,
    ensure_wallet,
    freeze_wallet,
    unfreeze_wallet,
)

pytestmark = pytest.mark.django_db

PHONES = iter(f"0803{n:07d}" for n in range(1, 10_000))


def make_user(email=None, **extra):
    n = next(PHONES)
    return User.objects.create_user(
        email or f"user{n}@example.com", "Str0ng!Passw0rd", phone=n, full_name="Test User", **extra
    )


@pytest.fixture
def system(db):
    call_command("seed_system_accounts")


@pytest.fixture
def user():
    return make_user()


@pytest.fixture
def client(user):
    c = APIClient()
    c.force_authenticate(user)
    return c


def acct(user):
    return Wallet.objects.get(user=user).ledger_account


def fund(user, amount, ref):
    return credit_customer_from_settlement(acct(user), amount, reference=ref)


def spend(user, amount, ref):
    return debit_customer_to_suspense(acct(user), amount, reference=ref)


def today():
    return timezone.now().astimezone(LAGOS).date()


# --------------------------------------------------------------------------- creation
def test_registering_creates_a_wallet_and_a_ledger_liability_account(user):
    wallet = Wallet.objects.get(user=user)
    account = wallet.ledger_account
    assert wallet.status == "active" and wallet.currency == "NGN" and wallet.balance == 0
    assert (account.type, account.kind, account.owner_id, account.normal_balance) == ("liability", "customer_wallet", user.pk, "credit")
    assert account.code == f"WLT-{user.pk}" and str(user.email) not in account.name


def test_the_register_endpoint_creates_the_wallet(db):
    response = APIClient().post(
        "/api/v1/auth/register/",
        {"email": "new@example.com", "phone": "08031112222", "full_name": "New Person",
         "password": "Str0ng!Passw0rd#1", "password_confirm": "Str0ng!Passw0rd#1"},
        format="json",
    )
    assert response.status_code == 201, response.content
    assert Wallet.objects.filter(user__email="new@example.com").exists()


def test_ensure_wallet_is_idempotent(user):
    first, second = ensure_wallet(user), ensure_wallet(user)
    assert first.pk == second.pk
    assert Wallet.objects.filter(user=user).count() == 1
    assert Account.objects.filter(owner=user, code=f"WLT-{user.pk}").count() == 1


def test_a_failure_creating_the_wallet_rolls_the_user_back(db):
    with mock.patch.object(receivers, "ensure_wallet", side_effect=RuntimeError("boom")):
        with pytest.raises(RuntimeError), transaction.atomic():
            make_user("rollback@example.com")
    assert not User.objects.filter(email="rollback@example.com").exists()


def test_staff_roles_do_not_get_wallets(db):
    staff = make_user(role="support")
    assert not Wallet.objects.filter(user=staff).exists()
    c = APIClient()
    c.force_authenticate(staff)
    assert c.get("/api/v1/wallet/").status_code == 404


def test_a_user_without_a_wallet_is_healed_on_first_read(db):
    post_save.disconnect(dispatch_uid="wallets.create_wallet_for_new_user", sender=User)
    try:
        old_user = make_user()
    finally:
        post_save.connect(receivers.create_wallet_for_new_user, sender=User, dispatch_uid="wallets.create_wallet_for_new_user")
    assert not Wallet.objects.filter(user=old_user).exists()
    c = APIClient()
    c.force_authenticate(old_user)
    assert c.get("/api/v1/wallet/").status_code == 200
    assert Wallet.objects.filter(user=old_user).count() == 1


def test_backfill_wallets_command(db):
    post_save.disconnect(dispatch_uid="wallets.create_wallet_for_new_user", sender=User)
    try:
        make_user(), make_user()
    finally:
        post_save.connect(receivers.create_wallet_for_new_user, sender=User, dispatch_uid="wallets.create_wallet_for_new_user")
    call_command("backfill_wallets")
    call_command("backfill_wallets")  # second run changes nothing
    assert Wallet.objects.count() == User.objects.count() == 2


# --------------------------------------------------------------------------- GET /wallet/
def test_wallet_endpoint_shows_ledger_balance_in_kobo_and_naira(client, user, system):
    fund(user, 250_050, "F1")
    body = client.get("/api/v1/wallet/").json()
    assert body["balance_kobo"] == 250_050 and body["balance_naira"] == "2,500.50"
    assert body["currency"] == "NGN" and body["status"] == "active"
    assert body["tier"] == 1 and body["remaining_daily_limit_kobo"] == 5_000_000  # Part 21: new users start at tier 1 (N50,000/day)
    assert "ledger_account" not in body and "user" not in body


def test_remaining_daily_limit_is_limit_minus_todays_outflow(client, user, system):
    fund(user, 100_000, "F1")
    spend(user, 30_000, "S1")
    with mock.patch("apps.wallets.serializers.get_limits", return_value=WalletLimits(tier=1, daily_limit=50_000, max_balance=300_000)):
        body = client.get("/api/v1/wallet/").json()
    assert body["tier"] == 1 and body["daily_outflow_kobo"] == 30_000 and body["remaining_daily_limit_kobo"] == 20_000
    assert body["limits"]["max_balance_kobo"] == 300_000


def test_outflow_ignores_money_returned_by_a_reversal_and_other_days(user, system):
    fund(user, 100_000, "F1")
    wallet = Wallet.objects.get(user=user)
    reverse_entry(spend(user, 40_000, "S1"))
    spend(user, 10_000, "S2")
    assert daily_outflow_kobo(wallet) == 10_000
    assert daily_outflow_kobo(wallet, now=timezone.now() + timedelta(days=1)) == 0  # tomorrow starts at zero


def test_the_balance_cannot_be_written_through_the_api(client, user, system):
    for method in ("post", "put", "patch", "delete"):
        assert getattr(client, method)("/api/v1/wallet/", {"balance_kobo": 10**9}, format="json").status_code == 405
    assert Wallet.objects.get(user=user).balance == 0


def test_a_frozen_wallet_is_still_readable_and_says_so(client, user, system):
    freeze_wallet(Wallet.objects.get(user=user), reason="fraud review")
    body = client.get("/api/v1/wallet/").json()
    assert body["status"] == "frozen"


def test_unauthenticated_requests_are_rejected(db):
    for path in ("/api/v1/wallet/", "/api/v1/wallet/transactions/", "/api/v1/wallet/statement/"):
        assert APIClient().get(path).status_code == 401


# --------------------------------------------------------------------------- isolation
def test_users_only_see_their_own_wallet_and_transactions(client, user, system):
    other = make_user()
    fund(user, 111_100, "MINE")
    fund(other, 999_900, "THEIRS")
    assert client.get("/api/v1/wallet/").json()["balance_kobo"] == 111_100
    refs = {row["reference"] for row in client.get("/api/v1/wallet/transactions/").json()["results"]}
    assert refs == {"MINE"}
    statement = client.get("/api/v1/wallet/statement/", {"date_from": today(), "date_to": today()}).json()
    assert [l["reference"] for l in statement["lines"]] == ["MINE"]


def test_transactions_do_not_leak_counterparty_accounts_or_metadata(client, user, system):
    LedgerService.post(
        "META", "adjustment",
        [(acct(user), "credit", 5), (Account.objects.get(code="SYS-OPERATIONAL-FLOAT"), "debit", 5)],
        metadata={"secret": "internal"},
    )
    row = client.get("/api/v1/wallet/transactions/").json()["results"][0]
    assert set(row) == {"id", "reference", "type", "direction", "amount_kobo", "amount_naira", "balance_after_kobo",
                        "balance_after_naira", "description", "status", "created_at"}


# --------------------------------------------------------------------------- transactions list + filters
@pytest.fixture
def history(user, system):
    fund(user, 100_000, "H-FUND")
    reverse_entry(spend(user, 20_000, "H-HOLD"))
    return user


def rows(client, **params):
    response = client.get("/api/v1/wallet/transactions/", params)
    assert response.status_code == 200, response.content
    return response.json()["results"]


def test_transactions_are_newest_first_and_paginated(client, history):
    body = client.get("/api/v1/wallet/transactions/", {"page_size": 2}).json()
    assert body["count"] == 3 and len(body["results"]) == 2 and body["next"]
    assert [r["reference"] for r in rows(client)] == ["REV:H-HOLD", "H-HOLD", "H-FUND"]


def test_direction_in_and_out_filters(client, history):
    assert {r["reference"] for r in rows(client, direction="out")} == {"H-HOLD"}
    assert {r["reference"] for r in rows(client, direction="in")} == {"H-FUND", "REV:H-HOLD"}
    assert rows(client, direction="out")[0]["direction"] == "out"


def test_type_filter(client, history):
    assert [r["reference"] for r in rows(client, type="wallet_funding")] == ["H-FUND"]
    assert [r["reference"] for r in rows(client, type="reversal")] == ["REV:H-HOLD"]


def test_status_filter_marks_reversed_entries(client, history):
    assert [r["reference"] for r in rows(client, status="reversed")] == ["H-HOLD"]
    assert {r["reference"] for r in rows(client, status="successful")} == {"H-FUND", "REV:H-HOLD"}


def test_date_filters_use_inclusive_lagos_days(client, history):
    d = today()
    assert len(rows(client, date_from=d, date_to=d)) == 3
    assert rows(client, date_from=d + timedelta(days=1)) == []
    assert rows(client, date_to=d - timedelta(days=1)) == []


def test_bad_filter_values_are_a_400_not_a_500(client, history):
    assert client.get("/api/v1/wallet/transactions/", {"direction": "sideways"}).status_code == 400
    assert client.get("/api/v1/wallet/transactions/", {"date_from": "not-a-date"}).status_code == 400


# --------------------------------------------------------------------------- statement
def test_statement_balances_and_totals(client, history):
    d = today()
    s = client.get("/api/v1/wallet/statement/", {"date_from": d, "date_to": d}).json()
    assert (s["opening_balance_kobo"], s["closing_balance_kobo"]) == (0, 100_000)
    assert (s["total_in_kobo"], s["total_out_kobo"], s["count"]) == (120_000, 20_000, 3)
    assert [l["reference"] for l in s["lines"]] == ["H-FUND", "H-HOLD", "REV:H-HOLD"]  # oldest first


def test_statement_for_a_later_empty_period_carries_the_balance_forward(client, history):
    d = today() + timedelta(days=3)
    s = client.get("/api/v1/wallet/statement/", {"date_from": d, "date_to": d}).json()
    assert (s["opening_balance_kobo"], s["closing_balance_kobo"], s["count"]) == (100_000, 100_000, 0)


def test_statement_for_an_earlier_period_is_empty_and_zero(client, history):
    d = today() - timedelta(days=3)
    s = client.get("/api/v1/wallet/statement/", {"date_from": d, "date_to": d}).json()
    assert (s["opening_balance_kobo"], s["closing_balance_kobo"], s["count"]) == (0, 0, 0)


@pytest.mark.parametrize("params", [
    {}, {"date_from": "2026-11-01"}, {"date_from": "2026-11-10", "date_to": "2026-11-01"},
    {"date_from": "2024-01-01", "date_to": "2026-01-01"}, {"date_from": "x", "date_to": "y"},
])
def test_statement_validates_the_date_range(client, history, params):
    assert client.get("/api/v1/wallet/statement/", params).status_code == 400


def test_statement_refuses_oversized_ranges(client, history):
    d = today()
    with mock.patch("apps.wallets.views.MAX_STATEMENT_LINES", 2):
        assert client.get("/api/v1/wallet/statement/", {"date_from": d, "date_to": d}).status_code == 400


def test_statement_csv_export_and_formula_injection_guard(client, user, system):
    LedgerService.post(
        "EVIL", "adjustment",
        [(acct(user), "credit", 150), (Account.objects.get(code="SYS-OPERATIONAL-FLOAT"), "debit", 150)],
        description='=HYPERLINK("http://evil.example","click")',
    )
    d = today()
    response = client.get("/api/v1/wallet/statement/", {"date_from": d, "date_to": d, "export": "csv"})
    assert response.status_code == 200 and response["Content-Type"].startswith("text/csv")
    assert "attachment" in response["Content-Disposition"]
    table = list(csv.reader(io.StringIO(response.content.decode())))
    assert table[0][:4] == ["date_lagos", "reference", "type", "direction"]
    row = dict(zip(table[0], table[1]))
    assert row["amount_naira"] == "1.50" and row["direction"] == "in"
    assert row["description"].startswith("'=")  # neutralised, not executable in a spreadsheet


# --------------------------------------------------------------------------- freeze / unfreeze
def test_freezing_blocks_debits_but_not_credits_at_the_ledger(user, system):
    fund(user, 50_000, "F1")
    actor = make_user(role="compliance")
    wallet = freeze_wallet(Wallet.objects.get(user=user), reason="suspected fraud", actor=actor)
    user.refresh_from_db()
    assert wallet.status == "frozen" and user.is_frozen and user.frozen_reason == "suspected fraud"
    with pytest.raises(AccountFrozenError):
        spend(user, 1_000, "S1")
    fund(user, 1_000, "F2")  # deposits and refunds still land
    event = WalletStatusEvent.objects.get()
    assert (event.from_status, event.to_status, event.reason, event.actor_id) == ("active", "frozen", "suspected fraud", actor.pk)


def test_freeze_is_idempotent_and_records_one_event(user):
    wallet = Wallet.objects.get(user=user)
    freeze_wallet(wallet, reason="x")
    freeze_wallet(wallet, reason="x")
    assert WalletStatusEvent.objects.count() == 1


def test_unfreeze_restores_the_wallet_and_the_user(user, system):
    wallet = Wallet.objects.get(user=user)
    freeze_wallet(wallet, reason="review")
    unfreeze_wallet(wallet, reason="cleared", actor=make_user(role="compliance"))
    user.refresh_from_db()
    wallet.refresh_from_db()
    assert wallet.status == "active" and user.is_frozen is False and not user.frozen_reason
    fund(user, 5, "F1")
    spend(user, 5, "S1")  # debits work again
    assert [e.to_status for e in WalletStatusEvent.objects.order_by("id")] == ["frozen", "active"]


def test_unfreezing_an_active_wallet_is_a_no_op(user):
    unfreeze_wallet(Wallet.objects.get(user=user), reason="whatever")
    assert WalletStatusEvent.objects.count() == 0


def test_a_reason_is_required(user):
    wallet = Wallet.objects.get(user=user)
    for fn in (freeze_wallet, unfreeze_wallet):
        with pytest.raises(WalletStateError):
            fn(wallet, reason="  ")


def test_closed_wallets_cannot_be_frozen_or_unfrozen(user):
    Wallet.objects.filter(user=user).update(status="closed")
    wallet = Wallet.objects.get(user=user)
    for fn in (freeze_wallet, unfreeze_wallet):
        with pytest.raises(WalletStateError):
            fn(wallet, reason="x")


def test_status_events_are_append_only(user):
    freeze_wallet(Wallet.objects.get(user=user), reason="x")
    event = WalletStatusEvent.objects.get()
    event.reason = "changed"
    with pytest.raises(RuntimeError):
        event.save()
    with pytest.raises(RuntimeError):
        event.delete()


def test_the_database_rejects_an_unknown_wallet_status(user):
    from django.db import DatabaseError

    with pytest.raises(DatabaseError), transaction.atomic():
        Wallet.objects.filter(user=user).update(status="exploded")
