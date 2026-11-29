from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from apps.ledger.models import JournalLine
from apps.ledger.services import LedgerService, reverse_entry
from apps.wallets.models import Wallet
from apps.wallets.services import freeze_wallet

from .models import BankWithdrawal
from .services import _audit, _system_account


def _int_field(data, field):
    value = data.get(field)
    if isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _provider_reference(data):
    value = data.get("reference")
    return value if isinstance(value, str) else ""


def _recipient_code(data):
    recipient = data.get("recipient")
    if isinstance(recipient, dict):
        code = recipient.get("recipient_code")
        return code if isinstance(code, str) else ""
    if isinstance(recipient, str) and recipient.startswith("RCP_"):
        return recipient
    return ""


def _mark_needs_review(withdrawal, code, provider_status):
    withdrawal.state = BankWithdrawal.State.NEEDS_REVIEW
    withdrawal.status_code = code
    withdrawal.provider_status = provider_status
    withdrawal.last_reconciled_at = timezone.now()
    withdrawal.save(update_fields=["state", "status_code", "provider_status", "last_reconciled_at", "updated_at"])
    _audit(
        action="payout_needs_review",
        withdrawal=withdrawal,
        details={"reason_code": code, "provider_status": provider_status},
    )


def _validate_provider_data(withdrawal, data):
    if _provider_reference(data) != withdrawal.provider_reference:
        return "provider_reference_mismatch"
    if _int_field(data, "amount") != withdrawal.amount_kobo:
        return "provider_amount_mismatch"
    if data.get("currency") != "NGN":
        return "provider_currency_mismatch"
    recipient_code = _recipient_code(data)
    if recipient_code and recipient_code != withdrawal.beneficiary.recipient_code:
        return "provider_recipient_mismatch"
    if _int_field(data, "fee_charged") is None:
        return "provider_fee_missing"
    return ""


def _post_provider_fee(withdrawal, fee_kobo):
    if not fee_kobo:
        return None
    return LedgerService.post(
        f"WD:{withdrawal.pk}:PROVIDER-FEE",
        "payout_provider_fee",
        [
            (_system_account("SYS-PAYOUT-FEE-EXPENSE"), JournalLine.Direction.DEBIT, fee_kobo),
            (_system_account("SYS-OPERATIONAL-FLOAT"), JournalLine.Direction.CREDIT, fee_kobo),
        ],
        description="Bank payout provider fee",
        metadata={"withdrawal_id": withdrawal.pk},
    )


def _settle_customer_fee(withdrawal):
    if not withdrawal.fee_kobo:
        return None
    return LedgerService.post(
        f"WD:{withdrawal.pk}:FEE",
        "bank_payout_fee_settlement",
        [
            (_system_account("SYS-COMMISSION-PENDING"), JournalLine.Direction.DEBIT, withdrawal.fee_kobo),
            (_system_account("SYS-COMMISSION-AVAILABLE"), JournalLine.Direction.CREDIT, withdrawal.fee_kobo),
        ],
        description="Successful bank payout fee",
        metadata={"withdrawal_id": withdrawal.pk},
    )


def _settle_payout(withdrawal):
    payout = LedgerService.post(
        f"WD:{withdrawal.pk}:SETTLE",
        "bank_payout_settlement",
        [
            (_system_account("SYS-PAYOUT-SUSPENSE"), JournalLine.Direction.DEBIT, withdrawal.amount_kobo),
            (_system_account("SYS-OPERATIONAL-FLOAT"), JournalLine.Direction.CREDIT, withdrawal.amount_kobo),
        ],
        description="Bank payout settlement",
        metadata={"withdrawal_id": withdrawal.pk, "flow": withdrawal.flow},
    )
    fee_entry = _post_provider_fee(withdrawal, withdrawal.provider_fee_kobo)
    customer_fee_entry = _settle_customer_fee(withdrawal) if withdrawal.flow == BankWithdrawal.Flow.CUSTOMER_WALLET else None
    return payout, fee_entry, customer_fee_entry


def _release_failed_withdrawal(withdrawal):
    fee_entry = _post_provider_fee(withdrawal, withdrawal.provider_fee_kobo)
    if withdrawal.reserve_entry is None:
        _mark_needs_review(withdrawal, "reservation_missing", "failed")
        return
    reverse_entry(withdrawal.reserve_entry)
    withdrawal.provider_fee_entry = fee_entry
    withdrawal.state = BankWithdrawal.State.FAILED
    withdrawal.status_code = "provider_transfer_failed"
    withdrawal.completed_at = timezone.now()
    withdrawal.save(
        update_fields=[
            "provider_status",
            "provider_fee_kobo",
            "provider_fee_entry",
            "last_reconciled_at",
            "state",
            "status_code",
            "completed_at",
            "updated_at",
        ]
    )
    _audit(action="payout_failed_and_released", withdrawal=withdrawal)


def _reverse_successful_withdrawal(withdrawal):
    if withdrawal.settlement_entry is None or withdrawal.reserve_entry is None:
        _mark_needs_review(withdrawal, "settlement_missing", "reversed")
        return
    return_entry = LedgerService.post(
        f"WD:{withdrawal.pk}:RETURN",
        "bank_payout_return",
        [
            (_system_account("SYS-OPERATIONAL-FLOAT"), JournalLine.Direction.DEBIT, withdrawal.amount_kobo),
            (_system_account("SYS-PAYOUT-SUSPENSE"), JournalLine.Direction.CREDIT, withdrawal.amount_kobo),
        ],
        description="Returned bank payout",
        metadata={"withdrawal_id": withdrawal.pk, "flow": withdrawal.flow},
    )
    fee_reversal = reverse_entry(withdrawal.fee_settlement_entry) if withdrawal.fee_settlement_entry else None
    reserve_reversal = reverse_entry(withdrawal.reserve_entry)
    withdrawal.provider_return_entry = return_entry
    withdrawal.fee_reversal_entry = fee_reversal
    withdrawal.state = BankWithdrawal.State.REVERSED
    withdrawal.status_code = "provider_transfer_reversed"
    withdrawal.completed_at = timezone.now()
    withdrawal.save(
        update_fields=[
            "provider_return_entry",
            "fee_reversal_entry",
            "provider_status",
            "provider_fee_kobo",
            "last_reconciled_at",
            "state",
            "status_code",
            "completed_at",
            "updated_at",
        ]
    )
    _audit(
        action="payout_reversed_and_refunded",
        withdrawal=withdrawal,
        details={"reserve_reversal_id": reserve_reversal.pk},
    )


def apply_provider_status(*, provider_reference: str, provider_status: str, data: dict):
    if provider_status not in {"success", "failed", "reversed", "pending", "otp"}:
        return None
    with transaction.atomic():
        withdrawal = (
            BankWithdrawal.objects.select_for_update()
            .select_related("beneficiary")
            .filter(provider_reference=provider_reference)
            .first()
        )
        if withdrawal is None:
            return None
        withdrawal.provider_status = provider_status
        mismatch = _validate_provider_data(withdrawal, data)
        if mismatch:
            _mark_needs_review(withdrawal, mismatch, provider_status)
            return withdrawal

        provider_fee = _int_field(data, "fee_charged")
        withdrawal.provider_fee_kobo = provider_fee
        withdrawal.last_reconciled_at = timezone.now()

        if provider_status in {"pending", "otp"}:
            if provider_status == "otp":
                withdrawal.state = BankWithdrawal.State.NEEDS_REVIEW
                withdrawal.status_code = "provider_otp_required"
            withdrawal.save(
                update_fields=[
                    "provider_status",
                    "provider_fee_kobo",
                    "last_reconciled_at",
                    "state",
                    "status_code",
                    "updated_at",
                ]
            )
            return withdrawal

        if withdrawal.state == BankWithdrawal.State.SUCCESSFUL:
            if provider_status == "reversed":
                _reverse_successful_withdrawal(withdrawal)
            else:
                _audit(
                    action="stale_provider_failure_ignored",
                    withdrawal=withdrawal,
                    details={"provider_status": provider_status},
                )
            return withdrawal

        if withdrawal.state in {BankWithdrawal.State.FAILED, BankWithdrawal.State.REVERSED}:
            if withdrawal.state == BankWithdrawal.State.FAILED and provider_status == "success":
                withdrawal.state = BankWithdrawal.State.NEEDS_REVIEW
                withdrawal.status_code = "late_provider_success_after_refund"
                withdrawal.save(update_fields=["state", "status_code", "provider_status", "provider_fee_kobo", "updated_at"])
                if withdrawal.flow == BankWithdrawal.Flow.CUSTOMER_WALLET:
                    wallet = Wallet.objects.get(user_id=withdrawal.requester_id)
                    freeze_wallet(wallet, reason="Provider reported payout success after funds were refunded.")
                _audit(action="late_provider_success_requires_review", withdrawal=withdrawal)
            return withdrawal

        if provider_status == "failed":
            _release_failed_withdrawal(withdrawal)
            return withdrawal
        if provider_status == "reversed":
            if withdrawal.state != BankWithdrawal.State.SUCCESSFUL:
                _mark_needs_review(withdrawal, "reversal_before_success", provider_status)
            return withdrawal

        payout_entry, provider_fee_entry, customer_fee_entry = _settle_payout(withdrawal)
        withdrawal.settlement_entry = payout_entry
        withdrawal.provider_fee_entry = provider_fee_entry
        withdrawal.fee_settlement_entry = customer_fee_entry
        withdrawal.state = BankWithdrawal.State.SUCCESSFUL
        withdrawal.status_code = "provider_transfer_successful"
        withdrawal.completed_at = timezone.now()
        withdrawal.save(
            update_fields=[
                "provider_status",
                "provider_fee_kobo",
                "last_reconciled_at",
                "settlement_entry",
                "provider_fee_entry",
                "fee_settlement_entry",
                "state",
                "status_code",
                "completed_at",
                "updated_at",
            ]
        )
        _audit(action="payout_successful_and_settled", withdrawal=withdrawal)
        return withdrawal
