from django.core.management.base import BaseCommand

from apps.payments.seeding import seed_rules


class Command(BaseCommand):
    help = "Seed payment rules without overwriting existing rule values."

    def handle(self, *args, **options):
        seed_rules()
        self.stdout.write(self.style.SUCCESS("Rules seeded."))
