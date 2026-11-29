from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

from apps.kyc.services import KYC_ROLES, ensure_kyc_profile


class Command(BaseCommand):
    help = "Create KYC profiles (tier 1) for existing customer/merchant/agent users who have none. Safe to re-run."

    def handle(self, *args, **options):
        users = get_user_model().objects.filter(role__in=KYC_ROLES, kyc_profile__isnull=True)
        made = 0
        for user in users.iterator():
            ensure_kyc_profile(user)
            made += 1
        self.stdout.write(f"created {made} KYC profile(s)")
