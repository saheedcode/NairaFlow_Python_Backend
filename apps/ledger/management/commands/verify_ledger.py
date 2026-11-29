from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import F, Q, Sum
from django.db.models.functions import Coalesce

from apps.ledger.models import Account, JournalLine


class Command(BaseCommand):
    help = "Check that every journal is balanced and cached account balances match immutable journal lines."

    def handle(self, *args, **options):
        with transaction.atomic():
            accounts = list(Account.objects.select_for_update().order_by("pk"))
            totals = {
                row["account_id"]: row
                for row in JournalLine.objects.values("account_id").annotate(
                    debits=Coalesce(Sum("amount", filter=Q(direction="debit")), 0),
                    credits=Coalesce(Sum("amount", filter=Q(direction="credit")), 0),
                )
            }
            balance_mismatches = []
            for account in accounts:
                row = totals.get(account.pk, {})
                debit = row.get("debits", 0)
                credit = row.get("credits", 0)
                expected = debit - credit if account.normal_balance == "debit" else credit - debit
                if expected != account.cached_balance:
                    balance_mismatches.append(account.pk)

            unbalanced_entries = (
                JournalLine.objects.values("entry_id", "account__currency")
                .annotate(
                    debits=Coalesce(Sum("amount", filter=Q(direction="debit")), 0),
                    credits=Coalesce(Sum("amount", filter=Q(direction="credit")), 0),
                )
                .exclude(debits=F("credits"))
                .count()
            )

        if balance_mismatches or unbalanced_entries:
            raise CommandError(
                "Ledger integrity check failed: "
                f"{len(balance_mismatches)} account balance mismatch(es), "
                f"{unbalanced_entries} unbalanced journal group(s)."
            )
        self.stdout.write(self.style.SUCCESS(f"Ledger integrity check passed for {len(accounts)} account(s)."))
