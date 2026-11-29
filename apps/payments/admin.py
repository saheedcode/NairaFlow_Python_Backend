from django.contrib import admin

from .context import reset_actor, set_actor
from .models import FeeRule, LimitRule, ProviderSetting, RuleChangeLog, SystemSetting

VIEW_ROLES = {"admin", "ops", "compliance", "support"}


def _role(request):
    user = getattr(request, "user", None)
    return getattr(user, "role", None)


class RuleAdmin(admin.ModelAdmin):
    def has_module_permission(self, request):
        return _role(request) in VIEW_ROLES

    def has_view_permission(self, request, obj=None):
        return _role(request) in VIEW_ROLES

    def has_add_permission(self, request):
        return _role(request) == "admin"

    def has_change_permission(self, request, obj=None):
        return _role(request) == "admin"

    def has_delete_permission(self, request, obj=None):
        return _role(request) == "admin"

    def save_model(self, request, obj, form, change):
        token = set_actor(request.user)
        try:
            super().save_model(request, obj, form, change)
        finally:
            reset_actor(token)

    def delete_model(self, request, obj):
        token = set_actor(request.user)
        try:
            super().delete_model(request, obj)
        finally:
            reset_actor(token)

    def delete_queryset(self, request, queryset):
        token = set_actor(request.user)
        try:
            super().delete_queryset(request, queryset)
        finally:
            reset_actor(token)


@admin.register(LimitRule)
class LimitRuleAdmin(RuleAdmin):
    list_display = ("transaction_type", "channel", "per_transaction_max", "daily_total_max", "is_active")
    list_filter = ("is_active", "transaction_type", "channel")


@admin.register(FeeRule)
class FeeRuleAdmin(RuleAdmin):
    list_display = ("transaction_type", "channel", "flat_fee_kobo", "rate_bps", "is_active")
    list_filter = ("is_active", "transaction_type", "channel")


@admin.register(SystemSetting)
class SystemSettingAdmin(RuleAdmin):
    list_display = ("key", "value", "updated_at")


@admin.register(ProviderSetting)
class ProviderSettingAdmin(RuleAdmin):
    list_display = ("provider", "product", "is_enabled", "is_sandbox")


@admin.register(RuleChangeLog)
class RuleChangeLogAdmin(admin.ModelAdmin):
    list_display = ("model_label", "object_id", "action", "actor", "created_at")
    list_filter = ("model_label", "action")
    readonly_fields = ("model_label", "object_id", "object_repr", "action", "actor", "old_value", "new_value", "created_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
