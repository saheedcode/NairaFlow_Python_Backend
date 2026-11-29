"""Default KYC tiers (Part 21). Non-destructive: an existing tier row is never overwritten.

Registered into Part 20's seed_rules (see apps.py), and also called on demand when the first user registers
on an unseeded database, so registration can never fail just because seed_rules has not been run yet.
"""

from .models import KYCTier

NAIRA = 100  # kobo

# level, name, daily_limit, max_balance, requirements   (kobo; None = unlimited)
TIER_DEFAULTS = [
    (1, "Tier 1", 50_000 * NAIRA, 300_000 * NAIRA, []),
    (2, "Tier 2", 200_000 * NAIRA, 500_000 * NAIRA, ["bvn_or_nin"]),
    (3, "Tier 3", None, None, ["address", "government_id", "compliance_approval"]),
]


def seed_kyc_tiers():
    created = skipped = 0
    for level, name, daily, max_bal, reqs in TIER_DEFAULTS:
        _, made = KYCTier.objects.get_or_create(
            level=level,
            defaults={"name": name, "daily_limit": daily, "max_balance": max_bal, "requirements": reqs},
        )
        created += int(made)
        skipped += int(not made)
    return {"created": created, "skipped": skipped}
