from datetime import timedelta

from celery import shared_task
from django.db.models import Q
from django.utils import timezone

from .exceptions import ProviderOutcomeUnknown, ProviderRejected
from .models import BankWithdrawal, PayoutAuditEvent
from .provider import get_paystack_client
from .services import _dispatch_withdrawal
from .transitions import apply_provider_status


@shared_task
def reconcile_payouts():
    client = get_paystack_client()
    now = timezone.now()
    cutoff = now - timedelta(minutes=2)
    initiated_ids = list(
        BankWithdrawal.objects.filter(
            state=BankWithdrawal.State.INITIATED,
            dispatch_started_at__isnull=True,
        )
        .order_by("created_at")
        .values_list("pk", flat=True)[:100]
    )
    for withdrawal_id in initiated_ids:
        _dispatch_withdrawal(withdrawal_id, client)

    candidates = (
        BankWithdrawal.objects.filter(
            state__in=[BankWithdrawal.State.PROCESSING, BankWithdrawal.State.NEEDS_REVIEW],
        )
        .filter(Q(last_reconciled_at__isnull=True) | Q(last_reconciled_at__lt=cutoff))
        .exclude(status_code="provider_otp_required")
        .order_by("last_reconciled_at", "created_at")
    )

    for withdrawal in candidates.select_related("beneficiary")[:100]:
        BankWithdrawal.objects.filter(pk=withdrawal.pk).update(last_reconciled_at=now)
        try:
            data = client.verify_transfer(withdrawal.provider_reference)
        except ProviderRejected as exc:
            if exc.status_code == 404 and withdrawal.created_at < now - timedelta(minutes=15):
                BankWithdrawal.objects.filter(pk=withdrawal.pk).update(
                    state=BankWithdrawal.State.NEEDS_REVIEW,
                    status_code="provider_reference_not_found",
                )
                PayoutAuditEvent.objects.create(
                    action="provider_reference_not_found",
                    withdrawal=withdrawal,
                    details={"provider_status_code": 404},
                )
                continue
            if exc.status_code == 404:
                continue
            raise
        except ProviderOutcomeUnknown:
            continue

        provider_status = data.get("status", "")
        apply_provider_status(
            provider_reference=withdrawal.provider_reference,
            provider_status=provider_status,
            data=data,
        )
