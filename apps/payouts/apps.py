from django.apps import AppConfig
from django.core.exceptions import ValidationError


class PayoutsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.payouts"

    def ready(self):
        from apps.payments.models import KNOWN_SETTING_VALIDATORS

        from .services import ADMIN_DUAL_APPROVAL_KEY, ADMIN_STEP_UP_KEY

        def validate_step_up(value):
            if value != "password":
                raise ValidationError('must be "password" or remain unset')

        def validate_threshold(value):
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValidationError("must be a positive integer number of kobo")

        KNOWN_SETTING_VALIDATORS[ADMIN_STEP_UP_KEY] = validate_step_up
        KNOWN_SETTING_VALIDATORS[ADMIN_DUAL_APPROVAL_KEY] = validate_threshold
