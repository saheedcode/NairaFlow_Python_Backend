import hashlib
import json

from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import PayoutWebhookEvent
from .security import verify_paystack_signature
from .transitions import apply_provider_status

_EVENT_STATUS = {
    "transfer.success": "success",
    "transfer.failed": "failed",
    "transfer.reversed": "reversed",
}


def process_paystack_webhook(*, raw_body: bytes, headers) -> bool:
    if len(raw_body) > 1_000_000 or not verify_paystack_signature(raw_body, headers):
        return False
    try:
        payload = json.loads(raw_body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False
    if not isinstance(payload, dict) or not isinstance(payload.get("event"), str):
        return False
    event_type = payload["event"][:80]
    data = payload.get("data")
    if not isinstance(data, dict):
        return False
    reference = data.get("reference")
    reference = reference if isinstance(reference, str) else ""
    provider_status = _EVENT_STATUS.get(event_type, "")
    status_text = provider_status or (data.get("status") if isinstance(data.get("status"), str) else "")
    digest = hashlib.sha256(raw_body).hexdigest()

    try:
        with transaction.atomic():
            event = PayoutWebhookEvent.objects.create(
                payload_digest=digest,
                event_type=event_type,
                provider_reference=reference[:50],
                provider_status=status_text[:32],
            )
            if provider_status and reference:
                apply_provider_status(
                    provider_reference=reference,
                    provider_status=provider_status,
                    data=data,
                )
            event.processed = True
            event.processed_at = timezone.now()
            event.save(update_fields=["processed", "processed_at"])
    except IntegrityError:
        if PayoutWebhookEvent.objects.filter(payload_digest=digest).exists():
            return True
        raise
    return True
