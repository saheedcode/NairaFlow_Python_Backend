"""KYC admin: tiers are editable by role 'admin' only (and audited via Part 20's RuleChangeLog); profiles and
tier history are read-only, because tier moves go through kyc.services.set_profile_tier."""

from django.contrib import admin

from apps.payments.admin import VIEW_ROLES, RuleAdmin, _role

from .models import KYCProfile, KYCTier, KYCTierChange


@admin.register(KYCTier)
class KYCTierAdmin(RuleAdmin):
    list_display = ("level", "name", "daily_limit", "max_balance", "per_transaction_limit", "is_active")


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_module_permission(self, request):
        return _role(request) in VIEW_ROLES

    def has_view_permission(self, request, obj=None):
        return _role(request) in VIEW_ROLES

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(KYCProfile)
class KYCProfileAdmin(ReadOnlyAdmin):
    list_display = ("user", "current_tier", "status", "bvn_verified", "nin_verified", "address_verified", "updated_at")
    list_filter = ("current_tier", "status")
    search_fields = ("user__email",)


@admin.register(KYCTierChange)
class KYCTierChangeAdmin(ReadOnlyAdmin):
    list_display = ("profile", "from_level", "to_level", "reason", "actor", "created_at")
