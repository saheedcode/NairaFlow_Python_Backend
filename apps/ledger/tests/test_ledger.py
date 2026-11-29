import pytest
from django.core.management import CommandError, call_command

from apps.accounts.models import User
from apps.ledger.exceptions import (
    AccountFrozenError,
    DuplicateReferenceError,
    InsufficientFundsError,
    InvalidPostingError,
)
from apps.ledger.models import Account, JournalEntry
from apps.ledger.services import (
    LedgerService,
    credit_customer_from_settlement,
    debit_customer_to_suspense,
    reverse_entry,
)
from apps.wallets.models import Wallet
from apps.wallets.services import freeze_wallet

pytestmark = pytest.mark.django_db


@pytest.fixture
def user():
    return User.objects.create_user(
        "ledger@example.com",
        "Str0ng!Passw0rd",
        phone="08030000001",
        full_name="Ledger Test",
    )


@pytest.fixture
def system(db):
    call_command("seed_system_accounts")


def wallet_account(user):
    return Wallet.objects.get(user=user).ledger_account


def test_settlement_posts_balanced_kobo_and_updates_balances(user, system):
    account = wallet_account(user)

    entry = credit_customer_from_settlement(account, 125_050, reference="FUND-1")

    assert entry.lines.count() == 2
    assert sum(line.amount for line in entry.lines.filter(direction="debit")) == 125_050
    assert sum(line.amount for line in entry.lines.filter(direction="credit")) == 125_050
    account.refresh_from_db()
    assert account.cached_balance == 125_050
    assert account.normal_balance == "credit"
    assert entry.lines.get(account=account).balance_after == 125_050


@pytest.mark.parametrize("amount", [0, -1, 1.5, True])
def test_post_rejects_non_positive_integer_kobo(user, system, amount):
    account = wallet_account(user)
    float_account = Account.objects.get(code="SYS-OPERATIONAL-FLOAT")
    with pytest.raises(InvalidPostingError):
        LedgerService.post(
            "BAD-AMOUNT",
            "adjustment",
            [(float_account, "debit", amount), (account, "credit", amount)],
        )


def test_post_rejects_unbalanced_entries(user, system):
    account = wallet_account(user)
    float_account = Account.objects.get(code="SYS-OPERATIONAL-FLOAT")
    with pytest.raises(InvalidPostingError, match="balance"):
        LedgerService.post(
            "UNBALANCED",
            "adjustment",
            [(float_account, "debit", 100), (account, "credit", 99)],
        )
    assert not JournalEntry.objects.filter(reference="UNBALANCED").exists()


def test_reference_replay_is_idempotent_but_payload_reuse_is_rejected(user, system):
    account = wallet_account(user)
    original = credit_customer_from_settlement(account, 1_000, reference="FUND-REPLAY")

    replay = credit_customer_from_settlement(account, 1_000, reference="FUND-REPLAY")
    assert replay.pk == original.pk
    with pytest.raises(DuplicateReferenceError):
        credit_customer_from_settlement(account, 2_000, reference="FUND-REPLAY")
    assert account.__class__.objects.get(pk=account.pk).cached_balance == 1_000


def test_wallet_debit_requires_funds_and_is_blocked_when_frozen(user, system):
    account = wallet_account(user)
    with pytest.raises(InsufficientFundsError):
        debit_customer_to_suspense(account, 1, reference="NO-FUNDS")

    credit_customer_from_settlement(account, 1_000, reference="FUND-BEFORE-FREEZE")
    freeze_wallet(Wallet.objects.get(user=user), reason="risk review")
    with pytest.raises(AccountFrozenError):
        debit_customer_to_suspense(account, 1, reference="FROZEN-DEBIT")


def test_reversal_posts_one_immutable_compensating_entry(user, system):
    account = wallet_account(user)
    credit_customer_from_settlement(account, 2_000, reference="FUND-REVERSAL")
    original = debit_customer_to_suspense(account, 500, reference="PAYOUT-RESERVE")

    reversal = reverse_entry(original)

    assert reversal.reverses_id == original.pk
    assert reversal.reference == "REV:PAYOUT-RESERVE"
    assert reverse_entry(original).pk == reversal.pk
    account.refresh_from_db()
    assert account.cached_balance == 2_000
    with pytest.raises(RuntimeError, match="immutable"):
        original.save()
    with pytest.raises(RuntimeError, match="immutable"):
        original.lines.first().delete()
    with pytest.raises(RuntimeError, match="immutable"):
        JournalEntry.objects.filter(pk=original.pk).update(description="tampered")


def test_verify_ledger_detects_cached_balance_drift(user, system):
    account = wallet_account(user)
    credit_customer_from_settlement(account, 2_000, reference="FUND-VERIFY")
    call_command("verify_ledger")

    Account.objects.filter(pk=account.pk).update(cached_balance=1)
    with pytest.raises(CommandError, match="account balance mismatch"):
        call_command("verify_ledger")
