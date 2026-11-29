"""KYC profile + tier services (Part 21)."""

from __future__ import annotations

import logging
from typing import Optional

from django.db import transaction

from apps.payments.cache import cached_rows

from .models import REQUIREMENT_LABELS, KYCProfile, KYCTier, KYCTierChange
from .seeding import seed_kyc_tiers

logger = logging.getLogger(__name__)

KYC_ROLES = {"customer", "merchant", "agent"}  # same people who get wallets (Part 19)
STARTING_LEVEL = 1


class KYCError(Exception):
    """A requested KYC change is not allowed."""


def tiers_by_id() -> dict:
    """Active-or-not tier rows as dicts, via Part 20's versioned cache (invalidated on any KYCTier save)."""
    return cached_rows(KYCTier.cache_group, lambda: {r["id"]: r for r in KYCTier.objects.values()})


def tier_row(tier_id: int) -> dict:
    return tiers_by_id()[tier_id]


def ensure_kyc_profile(user) -> KYCProfile:
    """Create the user's profile at the starting tier if missing. Idempotent and race-safe."""
    with transaction.atomic():
        existing = KYCProfile.objects.filter(user=user).first()
        if existing:
            return existing
        start = KYCTier.objects.filter(level=STARTING_LEVEL).first()
        if start is None:  # unseeded database: heal rather than break registration
            seed_kyc_tiers()
            start = KYCTier.objects.get(level=STARTING_LEVEL)
        profile, _ = KYCProfile.objects.get_or_create(user=user, defaults={"current_tier": start})
        return profile


def get_limits_for_user(user):
    """Feeds wallets.services.get_limits (the Part 19 seam). Users without wallets get no limits."""
    from apps.wallets.services import WalletLimits  # local import: wallets does not import kyc at module level

    if getattr(user, "role", "customer") not in KYC_ROLES:
        return WalletLimits()
    profile = KYCProfile.objects.filter(user=user).first() or ensure_kyc_profile(user)
    row = tier_row(profile.current_tier_id)
    return WalletLimits(
        tier=row["level"],
        daily_limit=row["daily_limit"],
        max_balance=row["max_balance"],
        per_transaction=row["per_transaction_limit"],
    )


def set_profile_tier(user, level: int, *, reason: str, actor=None) -> KYCProfile:
    """Move a user to `level` (up or down). Locks the profile, so it serialises with LimitService.check.

    Part 22's verification flow and compliance decisions call this; the history row is append-only.
    """
    if not reason or not reason.strip():
        raise KYCError("a reason is required to change a KYC tier")
    ensure_kyc_profile(user)
    with transaction.atomic():
        profile = KYCProfile.objects.select_for_update().get(user=user)
        target = KYCTier.objects.filter(level=level, is_active=True).first()
        if target is None:
            raise KYCError(f"tier {level} does not exist or is not active")
        current = tier_row(profile.current_tier_id)["level"]
        if target.pk == profile.current_tier_id:
            return profile  # same tier: no-op, no history row
        profile.current_tier = target
        profile.save(update_fields=["current_tier", "updated_at"])
        KYCTierChange.objects.create(
            profile=profile, from_level=current, to_level=target.level, reason=reason[:255], actor=actor
        )
        logger.info("kyc tier changed", extra={"user_id": str(user.pk), "from": current, "to": target.level})
    return profile


# --------------------------------------------------------------------------- what is needed to upgrade
def _requirement_met(profile: KYCProfile, code: str) -> bool:
    return {
        "bvn_or_nin": profile.bvn_verified or profile.nin_verified,
        "address": profile.address_verified,
        "government_id": profile.id_document_verified,
        "compliance_approval": profile.compliance_approved,
    }.get(code, False)


def next_tier_row(current_level: int) -> Optional[dict]:
    higher = [r for r in tiers_by_id().values() if r["is_active"] and r["level"] > current_level]
    return min(higher, key=lambda r: r["level"]) if higher else None


def upgrade_requirements(profile: KYCProfile, target: dict) -> list[dict]:
    return [
        {"code": code, "label": REQUIREMENT_LABELS.get(code, code), "met": _requirement_met(profile, code)}
        for code in target["requirements"]
    ]
