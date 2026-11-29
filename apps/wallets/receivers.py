from django.conf import settings
from django.db.models.signals import post_save
from django.dispatch import receiver

from .services import WALLET_ROLES, ensure_wallet


@receiver(post_save, sender=settings.AUTH_USER_MODEL, dispatch_uid="wallets.create_wallet_for_new_user")
def create_wallet_for_new_user(sender, instance, created, raw=False, **kwargs):
    if raw or not created:
        return
    if getattr(instance, "role", "customer") in WALLET_ROLES:
        ensure_wallet(instance)
