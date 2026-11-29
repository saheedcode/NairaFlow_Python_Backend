from django.apps import AppConfig
from django.core.exceptions import ValidationError


def _validate_over_max_policy(value):
    if value not in ("reject", "hold"):
        raise ValidationError('must be "reject" or "hold"')


class KycConfig(AppConfig):
    name = "apps.kyc"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from apps.payments import seeding as payments_seeding
        from apps.payments.models import KNOWN_SETTING_VALIDATORS
        from apps.payments.signals import connect_model

        from . import checks, receivers  # noqa: F401  (signal + system check registration)
        from .models import OVER_MAX_BALANCE_POLICY, KYCTier
        from .seeding import seed_kyc_tiers

        connect_model(KYCTier)  # tier edits get the Part 20 audit trail and cache invalidation
        KNOWN_SETTING_VALIDATORS[OVER_MAX_BALANCE_POLICY] = _validate_over_max_policy
        if seed_kyc_tiers not in payments_seeding.SEEDERS:  # `seed_rules` now also seeds the KYC tiers
            payments_seeding.SEEDERS.append(seed_kyc_tiers)
