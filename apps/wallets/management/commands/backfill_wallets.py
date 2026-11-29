from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

from apps.wallets.services import WALLET_ROLES, ensure_wallet


class Command(BaseCommand):
    help = "Create missing wallets and ledger accounts for wallet-eligible users."

    def handle(self, *args, **options):
        user_model = get_user_model()
        created = 0
        for user in user_model.objects.filter(role__in=WALLET_ROLES).iterator():
            wallet_exists = hasattr(user, "wallet")
            if not wallet_exists:
                ensure_wallet(user)
                created += 1
        self.stdout.write(self.style.SUCCESS(f"Wallet backfill complete; created {created} wallet(s)."))
