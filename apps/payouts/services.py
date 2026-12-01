from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import timedelta

from django.contrib.auth.hashers import check_password
from django.db import IntegrityError, transaction
from django.db.models import BigIntegerField, Case, F, Prefetch, Q, Sum, When
from django.db.models.functions import TruncDate
from django.utils import timezone
from rest_framework.exceptions import NotFound, ValidationError

from apps.accounts.models import User
from apps.kyc.limits import LimitService
from apps.kyc.models import KYCProfile
from apps.ledger.exceptions import AccountFrozenError, InsufficientFundsError
from apps.ledger.models import Account, JournalEntry, JournalLine
from apps.ledger.services import LedgerService, reverse_entry
from apps.payments.models import SystemSetting
from apps.payments.pricing_math import InvalidKobo, require_kobo
from apps.wallets.models import Wallet
from apps.wallets.services import WALLET_ROLES

from .exceptions import (
    PayoutBalanceError,
    PayoutConfigurationError,
    PayoutConflict,
    PayoutNotAllowed,
    PayoutUnavailable,
    ProviderOutcomeUnknown,
    ProviderRejected,
)
from .models import (
    BankBeneficiary,
    BankWithdrawal,
    BeneficiaryProvision,
    PayoutAuditEvent,
)
from .pricing import calculate_payout_fee
from .provider import PaystackClient, get_paystack_client
from .security import mask_account_name, request_fingerprint

logger = logging.getLogger(__name__)

ADMIN_STEP_UP_KEY = "payouts.admin_step_up_method"
ADMIN_DUAL_APPROVAL_KEY = "payouts.admin_dual_approval_threshold_kobo"
_IDEMPOTENCY_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")
_ACCOUNT_RE = re.compile(r"^\d{10}$")
_BANK_CODE_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_ACTIVE_WITHDRAWAL_STATES = (
    BankWithdrawal.State.INITIATED,
    BankWithdrawal.State.PENDING_APPROVAL,
    BankWithdrawal.State.PROCESSING,
    BankWithdrawal.State.NEEDS_REVIEW,
)


@dataclass(frozen=True)
class BeneficiaryProvisionResult:
    provision: BeneficiaryProvision
    resolved_account_name: str | None = None


def _require_idempotency_key(value: str | None) -> str:
    if not value or not _IDEMPOTENCY_RE.fullmatch(value):
        raise ValidationError({"Idempotency-Key": "A key of 8-128 letters, digits, dot, underscore, colon or dash is required."})
    return value


def _audit(*, action, actor=None, withdrawal=None, beneficiary=None, reason="", details=None):
    return PayoutAuditEvent.objects.create(
        action=action,
        actor=actor,
        withdrawal=withdrawal,
        beneficiary=beneficiary,
        reason=reason[:255],
        details=details or {},
    )


def _system_account(code: str, *, lock=False) -> Account:
    accounts = Account.objects
    if lock:
        accounts = accounts.select_for_update()
    try:
        return accounts.get(code=code, currency=Account.Currency.NGN)
    except Account.DoesNotExist as exc:
        raise PayoutConfigurationError(f"Required ledger account {code} has not been seeded.") from exc


def _require_role_for_scope(user, scope):
    if scope == BankBeneficiary.Scope.CUSTOMER:
        if user.role not in WALLET_ROLES or not user.is_active:
            raise PayoutNotAllowed()
        return
    if scope == BankBeneficiary.Scope.ADMIN_EARNINGS:
        if user.role != User.Role.ADMIN or not user.is_staff or not user.is_active:
            raise PayoutNotAllowed()
        return
    raise ValidationError({"scope": "Unsupported beneficiary scope."})


def _admin_step_up(user, password: str | None, *, lock_settings=False):
    settings_qs = SystemSetting.objects
    if lock_settings:
        settings_qs = settings_qs.select_for_update()
    method = settings_qs.filter(key=ADMIN_STEP_UP_KEY).values_list("value", flat=True).first()
    if method != "password":
        raise PayoutConfigurationError(
            "Admin payout step-up authentication is unset. Configure an approved method before enabling withdrawals."
        )
    if not password or not check_password(password, user.password):
        raise PayoutNotAllowed("Re-authentication failed.")


def _admin_threshold(*, lock_settings=False) -> int:
    settings_qs = SystemSetting.objects
    if lock_settings:
        settings_qs = settings_qs.select_for_update()
    value = settings_qs.filter(key=ADMIN_DUAL_APPROVAL_KEY).values_list("value", flat=True).first()
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise PayoutConfigurationError("Admin payout dual-approval threshold is unset. Configure it before enabling withdrawals.")
    return value


def _customer_kyc_is_verified(user) -> bool:
    return KYCProfile.objects.filter(user=user, status=KYCProfile.Status.VERIFIED).exists()


def _provision_fingerprint(bank_code, account_number):
    return request_fingerprint(f"NGN|{bank_code}|{account_number}")


def _existing_provision(user, scope, idempotency_key, fingerprint):
    try:
        existing = BeneficiaryProvision.objects.select_related("beneficiary").get(
            requester=user,
            scope=scope,
            idempotency_key=idempotency_key,
        )
    except BeneficiaryProvision.DoesNotExist:
        return None
    if existing.request_fingerprint != fingerprint:
        raise PayoutConflict()
    return existing


def _mark_provision_failed(provision_id, code):
    BeneficiaryProvision.objects.filter(pk=provision_id, state=BeneficiaryProvision.State.PROCESSING).update(
        state=BeneficiaryProvision.State.FAILED,
        error_code=code,
        updated_at=timezone.now(),
    )


def provision_bank_beneficiary(
    user,
    *,
    scope: str,
    bank_code: str,
    account_number: str,
    idempotency_key: str,
    step_up_password: str | None = None,
) -> BeneficiaryProvisionResult:
    _require_role_for_scope(user, scope)
    idempotency_key = _require_idempotency_key(idempotency_key)
    if not _BANK_CODE_RE.fullmatch(bank_code):
        raise ValidationError({"bank_code": "Invalid provider bank code."})
    if not _ACCOUNT_RE.fullmatch(account_number):
        raise ValidationError({"account_number": "A 10-digit Nigerian bank account number is required."})
    fingerprint = _provision_fingerprint(bank_code, account_number)
    existing = _existing_provision(user, scope, idempotency_key, fingerprint)
    if existing:
        return BeneficiaryProvisionResult(existing)

    client = get_paystack_client()
    if scope == BankBeneficiary.Scope.ADMIN_EARNINGS:
        _admin_step_up(user, step_up_password)

    try:
        banks = client.list_banks()
    except (ProviderOutcomeUnknown, ProviderRejected):
        raise PayoutUnavailable() from None
    bank = next((row for row in banks if str(row.get("code")) == bank_code), None)
    if bank is None:
        raise ValidationError({"bank_code": "This bank is not currently listed by the configured provider."})

    try:
        with transaction.atomic():
            provision = BeneficiaryProvision.objects.create(
                requester=user,
                scope=scope,
                idempotency_key=idempotency_key,
                request_fingerprint=fingerprint,
            )
    except IntegrityError:
        existing = _existing_provision(user, scope, idempotency_key, fingerprint)
        if existing:
            return BeneficiaryProvisionResult(existing)
        raise

    try:
        resolved = client.resolve_account(account_number, bank_code)
    except ProviderRejected:
        _mark_provision_failed(provision.pk, "account_resolution_rejected")
        raise ValidationError({"account_number": "The provider could not verify this account."}) from None
    except ProviderOutcomeUnknown:
        return BeneficiaryProvisionResult(provision)

    resolved_number = re.sub(r"\D", "", resolved["account_number"])
    account_name = resolved["account_name"].strip()
    if resolved_number != account_number or not account_name:
        _mark_provision_failed(provision.pk, "provider_account_mismatch")
        raise PayoutUnavailable("The provider returned an invalid account resolution result.")

    try:
        recipient = client.create_recipient(name=account_name, account_number=account_number, bank_code=bank_code)
    except ProviderRejected:
        _mark_provision_failed(provision.pk, "recipient_creation_rejected")
        raise PayoutUnavailable("The provider could not save this beneficiary.") from None
    except ProviderOutcomeUnknown:
        return BeneficiaryProvisionResult(provision)

    beneficiary_status = BankBeneficiary.Status.PENDING_REVIEW
    try:
        with transaction.atomic():
            beneficiary, created = BankBeneficiary.objects.get_or_create(
                recipient_code=recipient["recipient_code"],
                defaults={
                    "owner": user,
                    "scope": scope,
                    "bank_code": bank_code,
                    "bank_name": bank["name"][:120],
                    "account_name_masked": mask_account_name(account_name)[:160],
                    "account_last4": resolved_number[-4:],
                    "status": beneficiary_status,
                },
            )
            if not created and (beneficiary.owner_id != user.pk or beneficiary.scope != scope):
                raise PayoutUnavailable("The provider returned a conflicting beneficiary record.")
            provision = BeneficiaryProvision.objects.select_for_update().get(pk=provision.pk)
            provision.beneficiary = beneficiary
            provision.state = BeneficiaryProvision.State.COMPLETED
            provision.error_code = ""
            provision.save(update_fields=["beneficiary", "state", "error_code", "updated_at"])
            _audit(
                action="beneficiary_created",
                actor=user,
                beneficiary=beneficiary,
                details={"scope": scope, "status": beneficiary.status},
            )
    except IntegrityError:
        _mark_provision_failed(provision.pk, "beneficiary_persistence_failed")
        raise
    provision.refresh_from_db()
    return BeneficiaryProvisionResult(provision, mask_account_name(account_name))


def list_banks() -> list[dict]:
    try:
        banks = get_paystack_client().list_banks()
    except (ProviderOutcomeUnknown, ProviderRejected):
        raise PayoutUnavailable() from None
    return [{"code": bank["code"], "name": bank["name"]} for bank in banks]


def verify_beneficiary(*, beneficiary_id: int, actor, decision: str, reason: str):
    if actor.role != User.Role.COMPLIANCE or not actor.is_staff:
        raise PayoutNotAllowed()
    if decision not in {BankBeneficiary.Status.ACTIVE, BankBeneficiary.Status.REJECTED}:
        raise ValidationError({"decision": "Must be active or rejected."})
    if not reason or not reason.strip():
        raise ValidationError({"reason": "A reason is required."})

    with transaction.atomic():
        try:
            beneficiary = BankBeneficiary.objects.select_for_update().get(pk=beneficiary_id)
        except BankBeneficiary.DoesNotExist:
            raise NotFound("Beneficiary not found.") from None
        if beneficiary.status != BankBeneficiary.Status.PENDING_REVIEW:
            raise ValidationError({"status": "Only beneficiaries pending review can be decided."})
        if decision == BankBeneficiary.Status.ACTIVE:
            if beneficiary.scope == BankBeneficiary.Scope.CUSTOMER and not _customer_kyc_is_verified(beneficiary.owner):
                raise ValidationError({"status": "Customer KYC must be verified before beneficiary approval."})
            if beneficiary.scope == BankBeneficiary.Scope.ADMIN_EARNINGS:
                owner = beneficiary.owner
                if owner.role != User.Role.ADMIN or not owner.is_staff:
                    raise ValidationError({"status": "The beneficiary owner is no longer an active administrator."})
            beneficiary.verified_at = timezone.now()
            beneficiary.verified_by = actor
        beneficiary.status = decision
        beneficiary.save(update_fields=["status", "verified_at", "verified_by", "updated_at"])
        _audit(
            action="beneficiary_reviewed",
            actor=actor,
            beneficiary=beneficiary,
            reason=reason,
            details={"decision": decision},
        )
    return beneficiary


def _withdrawal_fingerprint(flow, beneficiary_id, amount_kobo):
    return request_fingerprint(f"{flow}|{beneficiary_id}|{amount_kobo}")


def _existing_withdrawal(requester, flow, idempotency_key, fingerprint):
    try:
        withdrawal = BankWithdrawal.objects.select_related("beneficiary").get(
            requester=requester,
            flow=flow,
            idempotency_key=idempotency_key,
        )
    except BankWithdrawal.DoesNotExist:
        return None
    if withdrawal.request_fingerprint != fingerprint:
        raise PayoutConflict()
    return withdrawal


def _reserve_customer_withdrawal(withdrawal, wallet):
    lines = [
        (wallet.ledger_account, JournalLine.Direction.DEBIT, withdrawal.total_debit_kobo),
        (_system_account("SYS-PAYOUT-SUSPENSE"), JournalLine.Direction.CREDIT, withdrawal.amount_kobo),
    ]
    if withdrawal.fee_kobo:
        lines.append((_system_account("SYS-COMMISSION-PENDING"), JournalLine.Direction.CREDIT, withdrawal.fee_kobo))
    return LedgerService.post(
        f"WD:{withdrawal.pk}:RESERVE",
        "bank_payout_reserve",
        lines,
        description="Bank withdrawal reservation",
        metadata={"withdrawal_id": withdrawal.pk, "flow": withdrawal.flow},
    )


def _reserve_admin_withdrawal(withdrawal, commission_account):
    return LedgerService.post(
        f"WD:{withdrawal.pk}:RESERVE",
        "admin_earnings_payout_reserve",
        [
            (commission_account, JournalLine.Direction.DEBIT, withdrawal.total_debit_kobo),
            (_system_account("SYS-PAYOUT-SUSPENSE"), JournalLine.Direction.CREDIT, withdrawal.amount_kobo),
        ],
        description="Admin earnings withdrawal reservation",
        metadata={"withdrawal_id": withdrawal.pk, "flow": withdrawal.flow},
        minimum_balances={commission_account: withdrawal.total_debit_kobo},
    )


def _new_provider_reference():
    return f"nf-{uuid.uuid4().hex}"


def _withdrawal_reason(flow):
    if flow == BankWithdrawal.Flow.ADMIN_EARNINGS:
        return "NairaFlow earnings withdrawal"
    return "NairaFlow wallet withdrawal"


def _dispatch_withdrawal(withdrawal_id: int, client: PaystackClient | None = None):
    with transaction.atomic():
        withdrawal = BankWithdrawal.objects.select_for_update().select_related("beneficiary").get(pk=withdrawal_id)
        if withdrawal.state != BankWithdrawal.State.INITIATED or withdrawal.dispatch_started_at:
            return withdrawal
        client = client or get_paystack_client()
        withdrawal.dispatch_started_at = timezone.now()
        withdrawal.state = BankWithdrawal.State.PROCESSING
        withdrawal.save(update_fields=["dispatch_started_at", "state", "updated_at"])
        _audit(action="provider_transfer_dispatch_started", withdrawal=withdrawal)

    try:
        result = client.initiate_transfer(
            amount_kobo=withdrawal.amount_kobo,
            recipient_code=withdrawal.beneficiary.recipient_code,
            reference=withdrawal.provider_reference,
            reason=_withdrawal_reason(withdrawal.flow),
        )
    except ProviderRejected as exc:
        logger.warning(
            "payout provider rejected transfer request",
            extra={
                "withdrawal_id": withdrawal.pk,
                "provider_reference": withdrawal.provider_reference,
                "status": exc.status_code,
            },
        )
        BankWithdrawal.objects.filter(pk=withdrawal.pk).update(status_code="provider_request_rejected")
        PayoutAuditEvent.objects.create(
            action="provider_transfer_request_rejected",
            withdrawal=withdrawal,
            details={"provider_status_code": exc.status_code},
        )
        return BankWithdrawal.objects.get(pk=withdrawal.pk)
    except ProviderOutcomeUnknown:
        logger.warning(
            "payout provider outcome unknown",
            extra={"withdrawal_id": withdrawal.pk, "provider_reference": withdrawal.provider_reference},
        )
        PayoutAuditEvent.objects.create(action="provider_transfer_outcome_unknown", withdrawal=withdrawal)
        return BankWithdrawal.objects.get(pk=withdrawal.pk)

    provider_status = result.get("status", "")
    safe_status = provider_status if provider_status in {"pending", "otp", "success", "failed", "reversed"} else ""
    with transaction.atomic():
        current = BankWithdrawal.objects.select_for_update().get(pk=withdrawal.pk)
        if current.state == BankWithdrawal.State.PROCESSING:
            current.provider_transfer_code = str(result.get("transfer_code", ""))[:80]
            current.provider_status = safe_status
            if safe_status == "otp":
                current.state = BankWithdrawal.State.NEEDS_REVIEW
                current.status_code = "provider_otp_required"
            current.save(update_fields=["provider_transfer_code", "provider_status", "state", "status_code", "updated_at"])
            _audit(
                action="provider_transfer_accepted",
                withdrawal=current,
                details={"provider_status": safe_status or "unknown"},
            )
        return current


def create_customer_withdrawal(user, *, beneficiary_id, amount_kobo, idempotency_key):
    if user.role not in WALLET_ROLES or not user.is_active:
        raise PayoutNotAllowed()
    try:
        amount_kobo = require_kobo(amount_kobo)
    except InvalidKobo as exc:
        raise ValidationError({"amount_kobo": str(exc)}) from None
    idempotency_key = _require_idempotency_key(idempotency_key)
    fingerprint = _withdrawal_fingerprint(BankWithdrawal.Flow.CUSTOMER_WALLET, beneficiary_id, amount_kobo)
    existing = _existing_withdrawal(user, BankWithdrawal.Flow.CUSTOMER_WALLET, idempotency_key, fingerprint)
    if existing:
        if existing.state == BankWithdrawal.State.INITIATED and not existing.dispatch_started_at:
            return _dispatch_withdrawal(existing.pk)
        return existing

    client = get_paystack_client()
    with transaction.atomic():
        try:
            wallet = Wallet.objects.select_for_update(of=("self",)).select_related("ledger_account").get(user=user)
        except Wallet.DoesNotExist:
            raise NotFound("Wallet not found.") from None
        if wallet.status != Wallet.Status.ACTIVE or user.is_frozen:
            raise PayoutNotAllowed("This wallet cannot make withdrawals.")
        beneficiary = (
            BankBeneficiary.objects.select_for_update()
            .filter(
                pk=beneficiary_id,
                owner=user,
                scope=BankBeneficiary.Scope.CUSTOMER,
                status=BankBeneficiary.Status.ACTIVE,
            )
            .first()
        )
        if beneficiary is None:
            raise ValidationError({"beneficiary_id": "An active, verified beneficiary is required."})

        existing = _existing_withdrawal(user, BankWithdrawal.Flow.CUSTOMER_WALLET, idempotency_key, fingerprint)
        if existing:
            return existing
        fee = calculate_payout_fee(amount_kobo, "bank_withdrawal")
        total = amount_kobo + fee
        LimitService.check(
            user,
            total,
            "debit",
            transaction_type="bank_withdrawal",
            channel="bank",
        )
        withdrawal = BankWithdrawal.objects.create(
            requester=user,
            flow=BankWithdrawal.Flow.CUSTOMER_WALLET,
            beneficiary=beneficiary,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
            provider_reference=_new_provider_reference(),
            amount_kobo=amount_kobo,
            fee_kobo=fee,
            total_debit_kobo=total,
        )
        try:
            reserve_entry = _reserve_customer_withdrawal(withdrawal, wallet)
        except InsufficientFundsError:
            raise PayoutBalanceError() from None
        except AccountFrozenError:
            raise PayoutNotAllowed("This wallet cannot make withdrawals.") from None
        withdrawal.reserve_entry = reserve_entry
        withdrawal.save(update_fields=["reserve_entry", "updated_at"])
        _audit(
            action="customer_withdrawal_reserved",
            actor=user,
            withdrawal=withdrawal,
            details={"amount_kobo": amount_kobo, "fee_kobo": fee},
        )
    return _dispatch_withdrawal(withdrawal.pk, client)


def quote_customer_withdrawal(user, *, beneficiary_id, amount_kobo):
    if user.role not in WALLET_ROLES or not user.is_active:
        raise PayoutNotAllowed()
    try:
        amount_kobo = require_kobo(amount_kobo)
    except InvalidKobo as exc:
        raise ValidationError({"amount_kobo": str(exc)}) from None
    get_paystack_client()
    with transaction.atomic():
        try:
            wallet = Wallet.objects.select_for_update(of=("self",)).select_related("ledger_account").get(user=user)
        except Wallet.DoesNotExist:
            raise NotFound("Wallet not found.") from None
        if wallet.status != Wallet.Status.ACTIVE or user.is_frozen:
            raise PayoutNotAllowed("This wallet cannot make withdrawals.")
        beneficiary = BankBeneficiary.objects.filter(
            pk=beneficiary_id,
            owner=user,
            scope=BankBeneficiary.Scope.CUSTOMER,
            status=BankBeneficiary.Status.ACTIVE,
        ).first()
        if beneficiary is None:
            raise ValidationError({"beneficiary_id": "An active, verified beneficiary is required."})
        fee = calculate_payout_fee(amount_kobo, "bank_withdrawal")
        total = amount_kobo + fee
        LimitService.check(
            user,
            total,
            "debit",
            transaction_type="bank_withdrawal",
            channel="bank",
        )
        if wallet.ledger_account.cached_balance < total:
            raise PayoutBalanceError()
        return {
            "amount_kobo": amount_kobo,
            "fee_kobo": fee,
            "total_debit_kobo": total,
            "currency": "NGN",
        }


def _locked_admin_settings(actor, password):
    _admin_step_up(actor, password, lock_settings=True)
    return _admin_threshold(lock_settings=True)


def create_admin_earnings_withdrawal(
    actor,
    *,
    beneficiary_id,
    amount_kobo,
    idempotency_key,
    step_up_password,
):
    if actor.role != User.Role.ADMIN or not actor.is_staff or not actor.is_active:
        raise PayoutNotAllowed()
    try:
        amount_kobo = require_kobo(amount_kobo)
    except InvalidKobo as exc:
        raise ValidationError({"amount_kobo": str(exc)}) from None
    idempotency_key = _require_idempotency_key(idempotency_key)
    fingerprint = _withdrawal_fingerprint(BankWithdrawal.Flow.ADMIN_EARNINGS, beneficiary_id, amount_kobo)
    existing = _existing_withdrawal(actor, BankWithdrawal.Flow.ADMIN_EARNINGS, idempotency_key, fingerprint)
    if existing:
        if existing.state == BankWithdrawal.State.INITIATED and not existing.dispatch_started_at:
            return _dispatch_withdrawal(existing.pk)
        return existing

    client = get_paystack_client()
    with transaction.atomic():
        threshold = _locked_admin_settings(actor, step_up_password)
        commission_account = _system_account("SYS-COMMISSION-AVAILABLE")
        existing = _existing_withdrawal(actor, BankWithdrawal.Flow.ADMIN_EARNINGS, idempotency_key, fingerprint)
        if existing:
            return existing
        beneficiary = (
            BankBeneficiary.objects.select_for_update()
            .filter(
                pk=beneficiary_id,
                owner=actor,
                scope=BankBeneficiary.Scope.ADMIN_EARNINGS,
                status=BankBeneficiary.Status.ACTIVE,
            )
            .first()
        )
        if beneficiary is None:
            raise ValidationError({"beneficiary_id": "An active, verified admin beneficiary is required."})

        state = BankWithdrawal.State.PENDING_APPROVAL if amount_kobo >= threshold else BankWithdrawal.State.INITIATED
        withdrawal = BankWithdrawal.objects.create(
            requester=actor,
            flow=BankWithdrawal.Flow.ADMIN_EARNINGS,
            beneficiary=beneficiary,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
            provider_reference=_new_provider_reference(),
            amount_kobo=amount_kobo,
            fee_kobo=0,
            total_debit_kobo=amount_kobo,
            state=state,
        )
        try:
            reserve_entry = _reserve_admin_withdrawal(withdrawal, commission_account)
        except InsufficientFundsError:
            raise PayoutBalanceError("Settled available commission is insufficient.") from None
        withdrawal.reserve_entry = reserve_entry
        withdrawal.save(update_fields=["reserve_entry", "updated_at"])
        _audit(
            action="admin_earnings_withdrawal_reserved",
            actor=actor,
            withdrawal=withdrawal,
            details={"amount_kobo": amount_kobo, "state": state},
        )
    if withdrawal.state == BankWithdrawal.State.PENDING_APPROVAL:
        return withdrawal
    return _dispatch_withdrawal(withdrawal.pk, client)


def approve_admin_earnings_withdrawal(*, withdrawal_id, actor, step_up_password):
    if actor.role != User.Role.ADMIN or not actor.is_staff or not actor.is_active:
        raise PayoutNotAllowed()
    client = get_paystack_client()
    with transaction.atomic():
        _admin_step_up(actor, step_up_password, lock_settings=True)
        try:
            withdrawal = BankWithdrawal.objects.select_for_update().get(
                pk=withdrawal_id,
                flow=BankWithdrawal.Flow.ADMIN_EARNINGS,
            )
        except BankWithdrawal.DoesNotExist:
            raise NotFound("Withdrawal not found.") from None
        if withdrawal.state != BankWithdrawal.State.PENDING_APPROVAL:
            raise ValidationError({"state": "This withdrawal is not awaiting approval."})
        if withdrawal.requester_id == actor.pk:
            raise PayoutNotAllowed("A second administrator must approve this withdrawal.")
        withdrawal.approved_by = actor
        withdrawal.approved_at = timezone.now()
        withdrawal.state = BankWithdrawal.State.INITIATED
        withdrawal.save(update_fields=["approved_by", "approved_at", "state", "updated_at"])
        _audit(action="admin_earnings_withdrawal_approved", actor=actor, withdrawal=withdrawal)
    return _dispatch_withdrawal(withdrawal.pk, client)


def reject_admin_earnings_withdrawal(*, withdrawal_id, actor, step_up_password, reason):
    if actor.role != User.Role.ADMIN or not actor.is_staff or not actor.is_active:
        raise PayoutNotAllowed()
    if not reason or not reason.strip():
        raise ValidationError({"reason": "A reason is required."})
    with transaction.atomic():
        _admin_step_up(actor, step_up_password, lock_settings=True)
        try:
            withdrawal = BankWithdrawal.objects.select_for_update().get(
                pk=withdrawal_id,
                flow=BankWithdrawal.Flow.ADMIN_EARNINGS,
            )
        except BankWithdrawal.DoesNotExist:
            raise NotFound("Withdrawal not found.") from None
        if withdrawal.state != BankWithdrawal.State.PENDING_APPROVAL:
            raise ValidationError({"state": "This withdrawal is not awaiting approval."})
        if withdrawal.requester_id == actor.pk:
            raise PayoutNotAllowed("A second administrator must reject this withdrawal.")
        if withdrawal.reserve_entry is None:
            raise PayoutConfigurationError("The withdrawal reservation is missing.")
        reverse_entry(withdrawal.reserve_entry)
        withdrawal.state = BankWithdrawal.State.FAILED
        withdrawal.status_code = "approval_rejected"
        withdrawal.completed_at = timezone.now()
        withdrawal.save(update_fields=["state", "status_code", "completed_at", "updated_at"])
        _audit(action="admin_earnings_withdrawal_rejected", actor=actor, withdrawal=withdrawal, reason=reason)
    return withdrawal


def earnings_summary() -> dict:
    available = _system_account("SYS-COMMISSION-AVAILABLE")
    pending = _system_account("SYS-COMMISSION-PENDING")
    withdrawn = (
        BankWithdrawal.objects.filter(
            flow=BankWithdrawal.Flow.ADMIN_EARNINGS,
            state=BankWithdrawal.State.SUCCESSFUL,
        ).aggregate(
            total=Sum("amount_kobo")
        )["total"]
        or 0
    )
    in_flight = (
        BankWithdrawal.objects.filter(
            flow=BankWithdrawal.Flow.ADMIN_EARNINGS,
            state__in=_ACTIVE_WITHDRAWAL_STATES,
            reserve_entry__isnull=False,
            reserve_entry__reversal__isnull=True,
        ).aggregate(total=Sum("amount_kobo"))["total"]
        or 0
    )
    return {
        "available_kobo": int(available.cached_balance),
        "pending_kobo": int(pending.cached_balance),
        "withdrawn_kobo": int(withdrawn),
        "in_flight_kobo": int(in_flight),
        "settled_kobo": int(available.cached_balance) + int(in_flight) + int(withdrawn),
    }


def earnings_dashboard() -> dict:
    available = _system_account("SYS-COMMISSION-AVAILABLE")
    today = timezone.localdate()
    start_date = today - timedelta(days=29)
    commission_lines = JournalLine.objects.filter(
        account=available,
        created_at__date__gte=start_date,
        entry__created_at__date__lte=today,
    ).filter(
        Q(
            entry__transaction_type="commission_settlement",
            direction=JournalLine.Direction.CREDIT,
        )
        | Q(
            entry__transaction_type="reversal",
            entry__reverses__transaction_type="commission_settlement",
            direction=JournalLine.Direction.DEBIT,
        )
    )
    daily_totals = {
        row["day"]: int(row["total"] or 0)
        for row in commission_lines.annotate(day=TruncDate("created_at"))
        .values("day")
        .annotate(
            total=Sum(
                Case(
                    When(direction=JournalLine.Direction.CREDIT, then=F("amount")),
                    default=-F("amount"),
                    output_field=BigIntegerField(),
                )
            )
        )
    }
    daily_trend = [
        {
            "date": start_date + timedelta(days=offset),
            "settled_kobo": daily_totals.get(start_date + timedelta(days=offset), 0),
        }
        for offset in range(30)
    ]
    recent_settlements = (
        JournalEntry.objects.filter(
            transaction_type="commission_settlement",
            lines__account=available,
            lines__direction=JournalLine.Direction.CREDIT,
        )
        .order_by("-created_at", "-id")
        .prefetch_related(
            Prefetch(
                "lines",
                queryset=JournalLine.objects.filter(
                    account=available,
                    direction=JournalLine.Direction.CREDIT,
                ),
                to_attr="commission_lines",
            )
        )
        .distinct()[:10]
    )
    recent_settlements_data = [
        {
            "reference": entry.reference,
            "description": entry.description,
            "amount_kobo": sum(line.amount for line in entry.commission_lines),
            "created_at": entry.created_at,
        }
        for entry in recent_settlements
    ]
    recent_withdrawals = BankWithdrawal.objects.filter(
        flow=BankWithdrawal.Flow.ADMIN_EARNINGS,
    ).select_related("beneficiary", "requester").order_by("-created_at", "-id")[:10]
    return {
        "summary": earnings_summary(),
        "period_days": 30,
        "daily_trend": daily_trend,
        "recent_settlements": recent_settlements_data,
        "recent_withdrawals": list(recent_withdrawals),
    }
