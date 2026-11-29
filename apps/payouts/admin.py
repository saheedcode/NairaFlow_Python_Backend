from django.contrib import admin

from .models import BankBeneficiary, BankWithdrawal, BeneficiaryProvision, PayoutAuditEvent, PayoutWebhookEvent


class ReadOnlyPayoutAdmin(admin.ModelAdmin):
    def has_module_permission(self, request):
        return bool(request.user.is_active and request.user.is_staff and request.user.role in {"admin", "ops", "compliance"})

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(BankBeneficiary)
class BankBeneficiaryAdmin(ReadOnlyPayoutAdmin):
    list_display = ("id", "owner", "scope", "bank_name", "account_name_masked", "account_last4", "status", "created_at")
    list_filter = ("scope", "status", "bank_name")
    search_fields = ("owner__email", "owner__phone", "bank_name", "account_last4")
    fields = (
        "owner",
        "scope",
        "bank_name",
        "account_name_masked",
        "account_last4",
        "status",
        "verified_by",
        "verified_at",
        "created_at",
    )


@admin.register(BeneficiaryProvision)
class BeneficiaryProvisionAdmin(ReadOnlyPayoutAdmin):
    list_display = ("id", "requester", "scope", "state", "error_code", "created_at")
    list_filter = ("scope", "state")
    search_fields = ("requester__email",)
    fields = ("requester", "scope", "state", "error_code", "beneficiary", "created_at", "updated_at")


@admin.register(BankWithdrawal)
class BankWithdrawalAdmin(ReadOnlyPayoutAdmin):
    list_display = ("id", "requester", "flow", "amount_kobo", "fee_kobo", "state", "provider_reference", "created_at")
    list_filter = ("flow", "state")
    search_fields = ("provider_reference", "requester__email")
    fields = (
        "requester",
        "flow",
        "beneficiary",
        "provider_reference",
        "amount_kobo",
        "fee_kobo",
        "provider_fee_kobo",
        "state",
        "status_code",
        "approved_by",
        "approved_at",
        "created_at",
        "updated_at",
        "completed_at",
    )


@admin.register(PayoutAuditEvent)
class PayoutAuditEventAdmin(ReadOnlyPayoutAdmin):
    list_display = ("id", "action", "actor", "withdrawal", "beneficiary", "created_at")
    list_filter = ("action",)
    search_fields = ("action", "actor__email")
    fields = ("action", "actor", "withdrawal", "beneficiary", "reason", "details", "created_at")


@admin.register(PayoutWebhookEvent)
class PayoutWebhookEventAdmin(ReadOnlyPayoutAdmin):
    list_display = ("id", "event_type", "provider_reference", "provider_status", "processed", "received_at")
    list_filter = ("event_type", "provider_status", "processed")
    search_fields = ("provider_reference",)
    fields = ("event_type", "provider_reference", "provider_status", "processed", "received_at", "processed_at")
