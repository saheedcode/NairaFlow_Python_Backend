from django.conf import settings
from django.db.models.signals import post_save
from django.dispatch import receiver

from .services import KYC_ROLES, ensure_kyc_profile


@receiver(post_save, sender=settings.AUTH_USER_MODEL, dispatch_uid="kyc.create_profile_for_new_user")
def create_profile_for_new_user(sender, instance, created, raw=False, **kwargs):
    """Same transaction as the user insert (like the wallet): a failure rolls the registration back."""
    if raw or not created:
        return
    if getattr(instance, "role", "customer") in KYC_ROLES:
        ensure_kyc_profile(instance)
