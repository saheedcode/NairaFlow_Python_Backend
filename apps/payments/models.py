from __future__ import annotations

from copy import copy

from django.conf import settings
from django.db import models, transaction
from django.db.models import Q

KNOWN_SETTING_VALIDATORS = {}


def _check(condition, name):
    try:
        return models.CheckConstraint(condition=condition, name=name)
    except TypeError:
        return models.CheckConstraint(check=condition, name=name)


class AuditedRuleQuerySet(models.QuerySet):
    def update(self, **kwargs):
        if not kwargs:
            return 0
        if "pk" in kwargs or "id" in kwargs:
            raise ValueError("rule primary keys cannot be changed")
        from .signals import _invalidate, _log, snapshot

        with transaction.atomic():
            before_rows = list(self.select_for_update().order_by("pk"))
            before = {row.pk: snapshot(row) for row in before_rows}
            for row in before_rows:
                candidate = copy(row)
                for field, value in kwargs.items():
                    if hasattr(value, "resolve_expression"):
                        raise ValueError("expression updates are not supported for audited rules")
                    setattr(candidate, field, value)
                candidate.full_clean()

            changed = super().update(**kwargs)
            after_rows = self.model._base_manager.filter(pk__in=before).order_by("pk")
            for row in after_rows:
                after = snapshot(row)
                if before[row.pk] != after:
                    _log(row, "update", before[row.pk], after)
                    _invalidate(row.cache_group)
            return changed


AuditedRuleManager = models.Manager.from_queryset(AuditedRuleQuerySet)


class AuditedRule(models.Model):
    cache_group = "rules"
    objects = AuditedRuleManager()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class RuleChangeLog(models.Model):
    class Action(models.TextChoices):
        CREATE = "create", "Create"
        UPDATE = "update", "Update"
        DELETE = "delete", "Delete"

    model_label = models.CharField(max_length=100)
    object_id = models.CharField(max_length=64)
    object_repr = models.CharField(max_length=255)
    action = models.CharField(max_length=8, choices=Action.choices)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="payment_rule_changes",
    )
    old_value = models.JSONField(null=True, blank=True)
    new_value = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["model_label", "object_id"], name="payment_rule_log_obj_idx")]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("rule change logs are append-only")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("rule change logs are append-only")


class LimitRule(AuditedRule):
    cache_group = "limit_rules"

    transaction_type = models.CharField(max_length=40)
    channel = models.CharField(max_length=40, blank=True, default="")
    per_transaction_max = models.BigIntegerField(null=True, blank=True)
    daily_total_max = models.BigIntegerField(null=True, blank=True)
    min_amount = models.BigIntegerField(null=True, blank=True)
    daily_count_max = models.PositiveIntegerField(null=True, blank=True)
    priority = models.PositiveSmallIntegerField(default=0)
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-priority", "transaction_type", "channel", "id"]
        constraints = [
            _check(Q(per_transaction_max__isnull=True) | Q(per_transaction_max__gt=0), "limit_rule_ptx_positive"),
            _check(Q(daily_total_max__isnull=True) | Q(daily_total_max__gt=0), "limit_rule_daily_positive"),
            _check(Q(min_amount__isnull=True) | Q(min_amount__gt=0), "limit_rule_min_positive"),
            _check(Q(daily_count_max__isnull=True) | Q(daily_count_max__gt=0), "limit_rule_count_positive"),
            _check(
                Q(ends_at__isnull=True) | Q(starts_at__isnull=True) | Q(ends_at__gt=models.F("starts_at")),
                "limit_rule_time_order",
            ),
        ]
        indexes = [models.Index(fields=["transaction_type", "channel", "is_active"], name="limit_rule_lookup_idx")]

    def __str__(self):
        return f"{self.transaction_type}:{self.channel or '*'}"


class FeeRule(AuditedRule):
    cache_group = "fee_rules"

    transaction_type = models.CharField(max_length=40)
    channel = models.CharField(max_length=40, blank=True, default="")
    flat_fee_kobo = models.BigIntegerField(default=0)
    rate_bps = models.PositiveIntegerField(default=0)
    vat_bps = models.PositiveIntegerField(default=0)
    minimum_fee_kobo = models.BigIntegerField(null=True, blank=True)
    maximum_fee_kobo = models.BigIntegerField(null=True, blank=True)
    priority = models.PositiveSmallIntegerField(default=0)
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-priority", "transaction_type", "channel", "id"]
        constraints = [
            _check(Q(flat_fee_kobo__gte=0), "fee_rule_flat_nonnegative"),
            _check(Q(minimum_fee_kobo__isnull=True) | Q(minimum_fee_kobo__gte=0), "fee_rule_min_nonnegative"),
            _check(Q(maximum_fee_kobo__isnull=True) | Q(maximum_fee_kobo__gte=0), "fee_rule_max_nonnegative"),
            _check(
                Q(maximum_fee_kobo__isnull=True)
                | Q(minimum_fee_kobo__isnull=True)
                | Q(maximum_fee_kobo__gte=models.F("minimum_fee_kobo")),
                "fee_rule_range_order",
            ),
        ]
        indexes = [models.Index(fields=["transaction_type", "channel", "is_active"], name="fee_rule_lookup_idx")]

    def __str__(self):
        return f"{self.transaction_type}:{self.channel or '*'}"


class SystemSetting(AuditedRule):
    cache_group = "system_settings"

    key = models.CharField(max_length=120, unique=True)
    value = models.JSONField()
    description = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["key"]

    def clean(self):
        validator = KNOWN_SETTING_VALIDATORS.get(self.key)
        if validator:
            validator(self.value)

    def __str__(self):
        return self.key


class ProviderSetting(AuditedRule):
    cache_group = "provider_settings"

    provider = models.CharField(max_length=40)
    product = models.CharField(max_length=40)
    is_enabled = models.BooleanField(default=False)
    is_sandbox = models.BooleanField(default=True)

    class Meta:
        ordering = ["provider", "product"]
        constraints = [
            models.UniqueConstraint(fields=["provider", "product"], name="provider_setting_unique_product"),
        ]

    def __str__(self):
        return f"{self.provider}:{self.product}"
