from django.conf import settings
from django.db import models
from django.db.models import F, Q

from apps.ledger.models import JournalEntry


def _check(condition, name):
    try:
        return models.CheckConstraint(condition=condition, name=name)
    except TypeError:
        return models.CheckConstraint(check=condition, name=name)


class BankBeneficiary(models.Model):
    class Scope(models.TextChoices):
        CUSTOMER = "customer", "Customer wallet"
        ADMIN_EARNINGS = "admin_earnings", "Admin earnings"

    class Status(models.TextChoices):
        PENDING_REVIEW = "pending_review", "Pending ownership review"
        ACTIVE = "active", "Active"
        REJECTED = "rejected", "Rejected"

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="bank_beneficiaries")
    scope = models.CharField(max_length=20, choices=Scope.choices)
    provider = models.CharField(max_length=24, default="paystack")
    recipient_code = models.CharField(max_length=80, unique=True)
    bank_code = models.CharField(max_length=32)
    bank_name = models.CharField(max_length=120)
    account_name_masked = models.CharField(max_length=160)
    account_last4 = models.CharField(max_length=4)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING_REVIEW)
    verified_at = models.DateTimeField(null=True, blank=True)
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="verified_bank_beneficiaries",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["owner", "scope", "status"], name="payout_benef_owner_idx")]
        constraints = [
            _check(Q(scope__in=["customer", "admin_earnings"]), "payout_benef_scope_valid"),
            _check(Q(status__in=["pending_review", "active", "rejected"]), "payout_benef_status_valid"),
        ]

    def __str__(self):
        return f"{self.scope} bank beneficiary {self.pk}"


class BeneficiaryProvision(models.Model):
    class State(models.TextChoices):
        PROCESSING = "processing", "Processing"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    requester = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="beneficiary_provisions")
    scope = models.CharField(max_length=20, choices=BankBeneficiary.Scope.choices)
    idempotency_key = models.CharField(max_length=128)
    request_fingerprint = models.CharField(max_length=64)
    state = models.CharField(max_length=12, choices=State.choices, default=State.PROCESSING)
    beneficiary = models.ForeignKey(BankBeneficiary, null=True, blank=True, on_delete=models.PROTECT)
    error_code = models.CharField(max_length=40, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["requester", "scope", "idempotency_key"], name="payout_benef_idem_uniq"),
            _check(Q(scope__in=["customer", "admin_earnings"]), "payout_provision_scope_valid"),
            _check(Q(state__in=["processing", "completed", "failed"]), "payout_provision_state_valid"),
        ]


class BankWithdrawal(models.Model):
    class Flow(models.TextChoices):
        CUSTOMER_WALLET = "customer_wallet", "Customer wallet"
        ADMIN_EARNINGS = "admin_earnings", "Admin earnings"

    class State(models.TextChoices):
        INITIATED = "initiated", "Initiated"
        PENDING_APPROVAL = "pending_approval", "Pending approval"
        PROCESSING = "processing", "Processing"
        NEEDS_REVIEW = "needs_review", "Needs review"
        SUCCESSFUL = "successful", "Successful"
        FAILED = "failed", "Failed"
        REVERSED = "reversed", "Reversed"

    requester = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="bank_withdrawals")
    flow = models.CharField(max_length=20, choices=Flow.choices)
    beneficiary = models.ForeignKey(BankBeneficiary, on_delete=models.PROTECT, related_name="withdrawals")
    idempotency_key = models.CharField(max_length=128)
    request_fingerprint = models.CharField(max_length=64)
    provider_reference = models.CharField(max_length=50, unique=True)
    provider_transfer_code = models.CharField(max_length=80, blank=True, default="")
    provider_status = models.CharField(max_length=32, blank=True, default="")
    amount_kobo = models.BigIntegerField()
    fee_kobo = models.BigIntegerField(default=0)
    total_debit_kobo = models.BigIntegerField()
    provider_fee_kobo = models.BigIntegerField(null=True, blank=True)
    state = models.CharField(max_length=20, choices=State.choices, default=State.INITIATED)
    status_code = models.CharField(max_length=40, blank=True, default="")
    reserve_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="reserved_withdrawals"
    )
    settlement_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="settled_withdrawals"
    )
    fee_settlement_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="fee_settled_withdrawals"
    )
    provider_fee_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="provider_fee_withdrawals"
    )
    provider_return_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="returned_withdrawals"
    )
    fee_reversal_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="fee_reversed_withdrawals"
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="approved_bank_withdrawals",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    dispatch_started_at = models.DateTimeField(null=True, blank=True)
    last_reconciled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["state", "created_at"], name="payout_withdraw_state_idx"),
            models.Index(fields=["requester", "flow", "created_at"], name="payout_withdraw_owner_idx"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["requester", "flow", "idempotency_key"], name="payout_withdraw_idem_uniq"),
            _check(Q(amount_kobo__gt=0), "payout_withdraw_amount_gt_0"),
            _check(Q(fee_kobo__gte=0), "payout_withdraw_fee_gte_0"),
            _check(
                Q(provider_fee_kobo__isnull=True) | Q(provider_fee_kobo__gte=0),
                "payout_withdraw_provider_fee_valid",
            ),
            _check(Q(total_debit_kobo=F("amount_kobo") + F("fee_kobo")), "payout_withdraw_total_matches"),
            _check(
                Q(flow__in=["customer_wallet", "admin_earnings"]),
                "payout_withdraw_flow_valid",
            ),
            _check(
                Q(
                    state__in=[
                        "initiated",
                        "pending_approval",
                        "processing",
                        "needs_review",
                        "successful",
                        "failed",
                        "reversed",
                    ]
                ),
                "payout_withdraw_state_valid",
            ),
        ]


class PayoutWebhookEvent(models.Model):
    payload_digest = models.CharField(max_length=64, unique=True)
    event_type = models.CharField(max_length=80)
    provider_reference = models.CharField(max_length=50, blank=True, default="")
    provider_status = models.CharField(max_length=32, blank=True, default="")
    processed = models.BooleanField(default=False)
    received_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-received_at", "-id"]
        indexes = [models.Index(fields=["provider_reference", "received_at"], name="payout_hook_ref_idx")]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            update_fields = kwargs.get("update_fields")
            if not update_fields or set(update_fields) - {"processed", "processed_at"}:
                raise RuntimeError("payout webhook event details are immutable")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("payout webhook events are append-only")


class PayoutAuditEvent(models.Model):
    withdrawal = models.ForeignKey(BankWithdrawal, null=True, blank=True, on_delete=models.PROTECT, related_name="audit_events")
    beneficiary = models.ForeignKey(BankBeneficiary, null=True, blank=True, on_delete=models.PROTECT, related_name="audit_events")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="payout_audit_events"
    )
    action = models.CharField(max_length=48)
    reason = models.CharField(max_length=255, blank=True, default="")
    details = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["action", "created_at"], name="payout_audit_action_idx")]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("payout audit events are append-only")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("payout audit events are append-only")
