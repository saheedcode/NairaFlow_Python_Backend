from django.core.management.base import BaseCommand, CommandError

from apps.ledger.models import Account

SYSTEM_ACCOUNTS = (
    ("SYS-OPERATIONAL-FLOAT", "Operational settlement float", Account.Type.ASSET, Account.Kind.OPERATIONAL_FLOAT),
    ("SYS-PAYOUT-SUSPENSE", "Payout suspense", Account.Type.LIABILITY, Account.Kind.PAYOUT_SUSPENSE),
    ("SYS-COMMISSION-PENDING", "Pending payout commission", Account.Type.LIABILITY, Account.Kind.COMMISSION),
    ("SYS-COMMISSION-AVAILABLE", "Available platform commission", Account.Type.REVENUE, Account.Kind.COMMISSION),
    ("SYS-PAYOUT-FEE-EXPENSE", "Payout provider fee expense", Account.Type.EXPENSE, Account.Kind.GENERAL),
)


class Command(BaseCommand):
    help = "Create required system ledger accounts without overwriting existing account settings."

    def handle(self, *args, **options):
        for code, name, account_type, kind in SYSTEM_ACCOUNTS:
            account, _ = Account.objects.get_or_create(
                code=code,
                defaults={
                    "name": name,
                    "type": account_type,
                    "kind": kind,
                    "currency": Account.Currency.NGN,
                },
            )
            if (
                account.type != account_type
                or account.kind != kind
                or account.currency != Account.Currency.NGN
                or account.owner_id is not None
            ):
                raise CommandError(f"System account {code} has an unexpected chart configuration.")
        self.stdout.write(self.style.SUCCESS("System ledger accounts are present."))
