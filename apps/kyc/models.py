"""KYC tiers and profiles (Part 21). Tier limits live in the database (KYCTier), never in code.

KYCTier reuses Part 20's AuditedRule base, so every edit is validated, written to RuleChangeLog (who/old/new)
and invalidates the rule cache.
"""

from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from apps.payments.models import AuditedRule


def _check(condition, name):
    try:
        return models.CheckConstraint(condition=condition, name=name)  # Django 5.1+
    except TypeError:
        return models.CheckConstraint(check=condition, name=name)  # Django 5.0


# SystemSetting key (Part 20): what to do with a credit that would push a wallet over its tier's max balance.
OVER_MAX_BALANCE_POLICY = "kyc.over_max_balance_policy"  # "reject" (default) or "hold"

# What a tier asks for before a user can move up to it. Part 22 sets the matching profile flags.
REQUIREMENT_LABELS = {
    "bvn_or_nin": "Verify your BVN or NIN",
    "address": "Verify your address",
    "government_id": "Upload a government-issued ID",
    "compliance_approval": "Compliance approval",
}


class KYCTier(AuditedRule):
    """Limits are integer kobo; NULL means unlimited. `requirements` lists what is needed to reach this tier."""

    cache_group = "kyc_tiers"

    level = models.PositiveSmallIntegerField(unique=True)
    name = models.CharField(max_length=50)
    daily_limit = models.BigIntegerField(null=True, blank=True, help_text="kobo of outflow per Lagos day; blank = unlimited")
    max_balance = models.BigIntegerField(null=True, blank=True, help_text="kobo; blank = unlimited")
    per_transaction_limit = models.BigIntegerField(null=True, blank=True, help_text="kobo; blank = none")
    requirements = models.JSONField(default=list, blank=True, help_text=f"Any of: {', '.join(REQUIREMENT_LABELS)}")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["level"]
        constraints = [
            _check(Q(level__gte=1), "kyctier_level_gte_1"),
            _check(Q(daily_limit__isnull=True) | Q(daily_limit__gt=0), "kyctier_daily_gt_0"),
            _check(Q(max_balance__isnull=True) | Q(max_balance__gt=0), "kyctier_maxbal_gt_0"),
            _check(Q(per_transaction_limit__isnull=True) | Q(per_transaction_limit__gt=0), "kyctier_ptx_gt_0"),
        ]

    def __str__(self):
        return f"Tier {self.level} ({self.name})"

    def clean(self):
        if not isinstance(self.requirements, list):
            raise ValidationError({"requirements": "Must be a JSON list."})
        unknown = [r for r in self.requirements if r not in REQUIREMENT_LABELS]
        if unknown:
            raise ValidationError({"requirements": f"Unknown requirement(s): {', '.join(map(str, unknown))}"})


class KYCProfile(models.Model):
    class Status(models.TextChoices):
        UNVERIFIED = "unverified"
        PENDING = "pending"
        VERIFIED = "verified"
        REJECTED = "rejected"

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="kyc_profile")
    current_tier = models.ForeignKey(KYCTier, on_delete=models.PROTECT, related_name="profiles")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.UNVERIFIED)
    bvn_verified = models.BooleanField(default=False)
    nin_verified = models.BooleanField(default=False)
    address_verified = models.BooleanField(default=False)
    # Beyond the Part 21 field list: Part 22's tier-3 rule needs these two to be recorded somewhere.
    id_document_verified = models.BooleanField(default=False)
    compliance_approved = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=["status"], name="kycprofile_status_idx")]

    def __str__(self):
        return f"KYC {self.user_id} tier {self.current_tier_id}"


class KYCTierChange(models.Model):
    """Append-only history of tier moves. (Part 37's AuditLog should also record these.)"""

    profile = models.ForeignKey(KYCProfile, on_delete=models.PROTECT, related_name="tier_changes")
    from_level = models.PositiveSmallIntegerField()
    to_level = models.PositiveSmallIntegerField()
    reason = models.CharField(max_length=255)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )  # null = automated (e.g. verification webhook)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("tier changes are append-only")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("tier changes are append-only")
