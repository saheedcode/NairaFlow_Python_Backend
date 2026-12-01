import hashlib
import hmac
import json

import pytest
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.kyc.models import KYCProfile
from apps.kyc.services import ensure_kyc_profile
from apps.ledger.models import Account
from apps.ledger.services import credit_customer_from_settlement, credit_platform_commission_from_settlement
from apps.payments.models import FeeRule, SystemSetting
from apps.payouts.exceptions import (
    PayoutBalanceError,
    PayoutConfigurationError,
    PayoutConflict,
    PayoutNotAllowed,
    ProviderOutcomeUnknown,
)
from apps.payouts.models import BankBeneficiary, BankWithdrawal, PayoutWebhookEvent
from apps.payouts.security import verify_paystack_signature
from apps.payouts.services import (
    ADMIN_DUAL_APPROVAL_KEY,
    ADMIN_STEP_UP_KEY,
    approve_admin_earnings_withdrawal,
    create_admin_earnings_withdrawal,
    create_customer_withdrawal,
    earnings_summary,
    provision_bank_beneficiary,
    quote_customer_withdrawal,
    verify_beneficiary,
)
from apps.payouts.transitions import apply_provider_status
from apps.payouts.webhooks import process_paystack_webhook
from apps.wallets.models import Wallet

pytestmark = pytest.mark.django_db


class FakePaystack:
    def __init__(self, account_name):
        self.account_name = account_name
        self.transfer_references = []
        self.recipient_calls = 0

    def list_banks(self):
        return [{"code": "044", "name": "Access Bank"}]

    def resolve_account(self, account_number, bank_code):
        assert bank_code == "044"
        return {"account_number": account_number, "account_name": self.account_name}

    def create_recipient(self, *, name, account_number, bank_code):
        self.recipient_calls += 1
        assert name == self.account_name
        assert account_number == "0123456789"
        assert bank_code == "044"
        return {"recipient_code": f"RCP_test_{self.recipient_calls}"}

    def initiate_transfer(self, *, amount_kobo, recipient_code, reference, reason):
        self.transfer_references.append(reference)
        return {"status": "pending", "transfer_code": "TRF_test"}


@pytest.fixture
def customer():
    call_command("seed_system_accounts")
    user = User.objects.create_user(
        "payout-customer@example.com",
        "Str0ng!Passw0rd",
        phone="08030000070",
        full_name="Payout Customer",
    )
    profile = ensure_kyc_profile(user)
    profile.status = KYCProfile.Status.VERIFIED
    profile.save(update_fields=["status", "updated_at"])
    credit_customer_from_settlement(Wallet.objects.get(user=user).ledger_account, 500_000, reference="PAYOUT-FUND")
    FeeRule.objects.create(
        transaction_type="bank_withdrawal",
        channel="bank",
        flat_fee_kobo=100,
        rate_bps=0,
        vat_bps=0,
    )
    return user


@pytest.fixture
def fake_paystack(monkeypatch):
    from apps.payouts import services

    client = FakePaystack("Payout Customer")
    monkeypatch.setattr(services, "get_paystack_client", lambda: client)
    return client


def create_customer_beneficiary(user, fake_paystack):
    result = provision_bank_beneficiary(
        user,
        scope=BankBeneficiary.Scope.CUSTOMER,
        bank_code="044",
        account_number="0123456789",
        idempotency_key="beneficiary-001",
    )
    assert result.provision.state == "completed"
    assert result.provision.beneficiary.status == BankBeneficiary.Status.PENDING_REVIEW
    assert result.resolved_account_name == "P*** C***"
    compliance = User.objects.create_user(
        "payout-compliance@example.com",
        "Str0ng!Passw0rd",
        phone="08030009999",
        full_name="Payout Compliance",
        role=User.Role.COMPLIANCE,
        is_staff=True,
    )
    beneficiary = verify_beneficiary(
        beneficiary_id=result.provision.beneficiary_id,
        actor=compliance,
        decision=BankBeneficiary.Status.ACTIVE,
        reason="Account ownership confirmed.",
    )
    assert beneficiary.status == BankBeneficiary.Status.ACTIVE
    return beneficiary


def test_customer_withdrawal_reserves_then_settles_and_reconciles_ledger(customer, fake_paystack):
    beneficiary = create_customer_beneficiary(customer, fake_paystack)
    wallet = Wallet.objects.get(user=customer)

    withdrawal = create_customer_withdrawal(
        customer,
        beneficiary_id=beneficiary.pk,
        amount_kobo=10_000,
        idempotency_key="customer-wd-001",
    )

    assert withdrawal.state == BankWithdrawal.State.PROCESSING
    assert withdrawal.fee_kobo == 100
    assert wallet.ledger_account.cached_balance == 489_900
    assert fake_paystack.transfer_references == [withdrawal.provider_reference]

    settled = apply_provider_status(
        provider_reference=withdrawal.provider_reference,
        provider_status="success",
        data={
            "reference": withdrawal.provider_reference,
            "amount": 10_000,
            "currency": "NGN",
            "fee_charged": 15,
            "recipient": {"recipient_code": beneficiary.recipient_code},
        },
    )
    wallet.ledger_account.refresh_from_db()
    assert settled.state == BankWithdrawal.State.SUCCESSFUL
    assert wallet.ledger_account.cached_balance == 489_900
    assert Account.objects.get(code="SYS-PAYOUT-SUSPENSE").cached_balance == 0
    assert Account.objects.get(code="SYS-COMMISSION-PENDING").cached_balance == 0
    assert Account.objects.get(code="SYS-COMMISSION-AVAILABLE").cached_balance == 100
    assert Account.objects.get(code="SYS-PAYOUT-FEE-EXPENSE").cached_balance == 15
    assert earnings_summary()["settled_kobo"] == 100
    call_command("verify_ledger")


def test_customer_withdrawal_quote_checks_fee_and_balance_without_reserving(customer, fake_paystack):
    beneficiary = create_customer_beneficiary(customer, fake_paystack)
    wallet = Wallet.objects.get(user=customer)

    quote = quote_customer_withdrawal(customer, beneficiary_id=beneficiary.pk, amount_kobo=10_000)

    assert quote == {
        "amount_kobo": 10_000,
        "fee_kobo": 100,
        "total_debit_kobo": 10_100,
        "currency": "NGN",
    }
    assert wallet.ledger_account.cached_balance == 500_000
    assert not BankWithdrawal.objects.exists()


def test_customer_withdrawal_idempotency_prevents_duplicate_transfer(customer, fake_paystack):
    beneficiary = create_customer_beneficiary(customer, fake_paystack)
    original = create_customer_withdrawal(
        customer,
        beneficiary_id=beneficiary.pk,
        amount_kobo=10_000,
        idempotency_key="customer-wd-002",
    )

    replay = create_customer_withdrawal(
        customer,
        beneficiary_id=beneficiary.pk,
        amount_kobo=10_000,
        idempotency_key="customer-wd-002",
    )
    assert replay.pk == original.pk
    assert fake_paystack.transfer_references == [original.provider_reference]

    with pytest.raises(PayoutConflict):
        create_customer_withdrawal(
            customer,
            beneficiary_id=beneficiary.pk,
            amount_kobo=10_001,
            idempotency_key="customer-wd-002",
        )


def test_unknown_provider_outcome_stays_processing_without_retrying_transfer(customer, fake_paystack, monkeypatch):
    beneficiary = create_customer_beneficiary(customer, fake_paystack)

    def unknown_outcome(**kwargs):
        raise ProviderOutcomeUnknown

    monkeypatch.setattr(fake_paystack, "initiate_transfer", unknown_outcome)
    withdrawal = create_customer_withdrawal(
        customer,
        beneficiary_id=beneficiary.pk,
        amount_kobo=10_000,
        idempotency_key="customer-wd-unknown",
    )

    assert withdrawal.state == BankWithdrawal.State.PROCESSING
    assert Wallet.objects.get(user=customer).ledger_account.cached_balance == 489_900
    replay = create_customer_withdrawal(
        customer,
        beneficiary_id=beneficiary.pk,
        amount_kobo=10_000,
        idempotency_key="customer-wd-unknown",
    )
    assert replay.pk == withdrawal.pk
    assert replay.state == BankWithdrawal.State.PROCESSING


def test_failed_webhook_refunds_once_and_duplicate_event_is_ignored(customer, fake_paystack, settings):
    beneficiary = create_customer_beneficiary(customer, fake_paystack)
    withdrawal = create_customer_withdrawal(
        customer,
        beneficiary_id=beneficiary.pk,
        amount_kobo=10_000,
        idempotency_key="customer-wd-003",
    )
    raw_body = json.dumps(
        {
            "event": "transfer.failed",
            "data": {
                "reference": withdrawal.provider_reference,
                "amount": 10_000,
                "currency": "NGN",
                "fee_charged": 0,
                "recipient": {"recipient_code": beneficiary.recipient_code},
            },
        },
        separators=(",", ":"),
    ).encode()
    settings.PAYSTACK_SECRET_KEY = "sk_test_webhook_secret"
    signature = hmac.new(settings.PAYSTACK_SECRET_KEY.encode(), raw_body, hashlib.sha512).hexdigest()
    headers = {"X-Paystack-Signature": signature}

    assert process_paystack_webhook(raw_body=raw_body, headers=headers)
    assert process_paystack_webhook(raw_body=raw_body, headers=headers)
    withdrawal.refresh_from_db()
    assert withdrawal.state == BankWithdrawal.State.FAILED
    assert Wallet.objects.get(user=customer).ledger_account.cached_balance == 500_000
    assert PayoutWebhookEvent.objects.count() == 1
    assert withdrawal.reserve_entry.reversal.reference == f"REV:{withdrawal.reserve_entry.reference}"
    call_command("verify_ledger")


def test_late_provider_success_after_refund_freezes_customer_wallet(customer, fake_paystack):
    beneficiary = create_customer_beneficiary(customer, fake_paystack)
    withdrawal = create_customer_withdrawal(
        customer,
        beneficiary_id=beneficiary.pk,
        amount_kobo=10_000,
        idempotency_key="customer-wd-late-success",
    )
    data = {
        "reference": withdrawal.provider_reference,
        "amount": 10_000,
        "currency": "NGN",
        "fee_charged": 0,
        "recipient": {"recipient_code": beneficiary.recipient_code},
    }

    failed = apply_provider_status(
        provider_reference=withdrawal.provider_reference,
        provider_status="failed",
        data=data,
    )
    assert failed.state == BankWithdrawal.State.FAILED
    assert Wallet.objects.get(user=customer).ledger_account.cached_balance == 500_000

    late_success = apply_provider_status(
        provider_reference=withdrawal.provider_reference,
        provider_status="success",
        data=data,
    )
    customer.refresh_from_db()
    assert late_success.state == BankWithdrawal.State.NEEDS_REVIEW
    assert customer.is_frozen
    assert Wallet.objects.get(user=customer).ledger_account.cached_balance == 500_000
    call_command("verify_ledger")


def test_current_timestamped_paystack_signature_is_verified(settings):
    raw_body = b'{"event":"transfer.success"}'
    timestamp = int(timezone.now().timestamp())
    secret = "whsec_current_test"
    key_id = "whk_test_key"
    settings.PAYSTACK_WEBHOOK_SIGNING_KEYS = [f"{key_id}:{secret}"]
    signature = hmac.new(secret.encode(), str(timestamp).encode() + b"." + raw_body, hashlib.sha512).hexdigest()
    headers = {"Paystack-Signature": f"t={timestamp},v1={key_id}:{signature}"}

    assert verify_paystack_signature(raw_body, headers, now=timestamp)
    assert not verify_paystack_signature(raw_body, headers, now=timestamp + 301)


def test_admin_withdrawal_is_fail_closed_without_step_up_and_threshold(fake_paystack):
    call_command("seed_system_accounts")
    admin = User.objects.create_user(
        "payout-admin@example.com",
        "Str0ng!Passw0rd",
        phone="08030000071",
        full_name="Payout Admin",
        role=User.Role.ADMIN,
        is_staff=True,
    )
    beneficiary = BankBeneficiary.objects.create(
        owner=admin,
        scope=BankBeneficiary.Scope.ADMIN_EARNINGS,
        recipient_code="RCP_admin_fail_closed",
        bank_code="044",
        bank_name="Access Bank",
        account_name_masked="P*** A***",
        account_last4="6789",
        status=BankBeneficiary.Status.ACTIVE,
        verified_at=timezone.now(),
    )

    with pytest.raises(PayoutConfigurationError):
        create_admin_earnings_withdrawal(
            admin,
            beneficiary_id=beneficiary.pk,
            amount_kobo=1_000,
            idempotency_key="admin-wd-001",
            step_up_password="Str0ng!Passw0rd",
        )
    assert not BankWithdrawal.objects.exists()


def test_admin_earnings_withdrawal_requires_second_admin_and_is_ledger_backed(fake_paystack):
    call_command("seed_system_accounts")
    requester = User.objects.create_user(
        "payout-requester@example.com",
        "Str0ng!Passw0rd",
        phone="08030000072",
        full_name="Payout Requester",
        role=User.Role.ADMIN,
        is_staff=True,
    )
    approver = User.objects.create_user(
        "payout-approver@example.com",
        "Str0ng!Passw0rd",
        phone="08030000073",
        full_name="Payout Approver",
        role=User.Role.ADMIN,
        is_staff=True,
    )
    SystemSetting.objects.create(key=ADMIN_STEP_UP_KEY, value="password")
    SystemSetting.objects.create(key=ADMIN_DUAL_APPROVAL_KEY, value=1_000)
    credit_platform_commission_from_settlement(2_000, reference="COMMISSION-SETTLEMENT")
    beneficiary = BankBeneficiary.objects.create(
        owner=requester,
        scope=BankBeneficiary.Scope.ADMIN_EARNINGS,
        recipient_code="RCP_admin_verified",
        bank_code="044",
        bank_name="Access Bank",
        account_name_masked="P*** R***",
        account_last4="6789",
        status=BankBeneficiary.Status.ACTIVE,
        verified_at=timezone.now(),
    )

    withdrawal = create_admin_earnings_withdrawal(
        requester,
        beneficiary_id=beneficiary.pk,
        amount_kobo=1_500,
        idempotency_key="admin-wd-002",
        step_up_password="Str0ng!Passw0rd",
    )
    assert withdrawal.state == BankWithdrawal.State.PENDING_APPROVAL
    assert Account.objects.get(code="SYS-COMMISSION-AVAILABLE").cached_balance == 500
    assert fake_paystack.transfer_references == []

    with pytest.raises(PayoutNotAllowed):
        approve_admin_earnings_withdrawal(
            withdrawal_id=withdrawal.pk,
            actor=requester,
            step_up_password="Str0ng!Passw0rd",
        )

    approved = approve_admin_earnings_withdrawal(
        withdrawal_id=withdrawal.pk,
        actor=approver,
        step_up_password="Str0ng!Passw0rd",
    )
    assert approved.state == BankWithdrawal.State.PROCESSING
    assert approved.approved_by_id == approver.pk
    assert fake_paystack.transfer_references == [withdrawal.provider_reference]

    apply_provider_status(
        provider_reference=withdrawal.provider_reference,
        provider_status="success",
        data={
            "reference": withdrawal.provider_reference,
            "amount": 1_500,
            "currency": "NGN",
            "fee_charged": 0,
            "recipient": {"recipient_code": beneficiary.recipient_code},
        },
    )
    assert earnings_summary() == {
        "settled_kobo": 2_000,
        "available_kobo": 500,
        "pending_kobo": 0,
        "withdrawn_kobo": 1_500,
        "in_flight_kobo": 0,
    }
    call_command("verify_ledger")


def test_admin_concurrent_overspend_is_rejected_under_ledger_lock(fake_paystack):
    call_command("seed_system_accounts")
    admin = User.objects.create_user(
        "payout-lock@example.com",
        "Str0ng!Passw0rd",
        phone="08030000074",
        full_name="Payout Lock",
        role=User.Role.ADMIN,
        is_staff=True,
    )
    SystemSetting.objects.create(key=ADMIN_STEP_UP_KEY, value="password")
    SystemSetting.objects.create(key=ADMIN_DUAL_APPROVAL_KEY, value=1_000)
    credit_platform_commission_from_settlement(2_000, reference="COMMISSION-LOCK-SETTLEMENT")
    beneficiary = BankBeneficiary.objects.create(
        owner=admin,
        scope=BankBeneficiary.Scope.ADMIN_EARNINGS,
        recipient_code="RCP_admin_lock",
        bank_code="044",
        bank_name="Access Bank",
        account_name_masked="P*** L***",
        account_last4="6789",
        status=BankBeneficiary.Status.ACTIVE,
        verified_at=timezone.now(),
    )

    create_admin_earnings_withdrawal(
        admin,
        beneficiary_id=beneficiary.pk,
        amount_kobo=1_500,
        idempotency_key="admin-wd-lock-1",
        step_up_password="Str0ng!Passw0rd",
    )
    with pytest.raises(PayoutBalanceError):
        create_admin_earnings_withdrawal(
            admin,
            beneficiary_id=beneficiary.pk,
            amount_kobo=600,
            idempotency_key="admin-wd-lock-2",
            step_up_password="Str0ng!Passw0rd",
        )


def test_admin_earnings_dashboard_returns_ledger_data_and_is_admin_only():
    call_command("seed_system_accounts")
    credit_platform_commission_from_settlement(1_250, reference="COMMISSION-DASHBOARD-1")
    admin = User.objects.create_user(
        "earnings-admin@example.com",
        "Str0ng!Passw0rd",
        phone="08030000075",
        full_name="Earnings Admin",
        role=User.Role.ADMIN,
        is_staff=True,
    )
    client = APIClient()
    client.force_authenticate(user=admin)

    response = client.get("/api/v1/admin/earnings/dashboard/")

    assert response.status_code == 200
    assert response.data["summary"]["available_kobo"] == 1_250
    assert response.data["summary"]["settled_kobo"] == 1_250
    assert response.data["period_days"] == 30
    assert sum(point["settled_kobo"] for point in response.data["daily_trend"]) == 1_250
    assert response.data["recent_settlements"][0]["reference"] == "COMMISSION-DASHBOARD-1"
    assert response.data["recent_settlements"][0]["amount_kobo"] == 1_250

    customer = User.objects.create_user(
        "earnings-customer@example.com",
        "Str0ng!Passw0rd",
        phone="08030000076",
        full_name="Earnings Customer",
    )
    client.force_authenticate(user=customer)
    assert client.get("/api/v1/admin/earnings/dashboard/").status_code == 403
