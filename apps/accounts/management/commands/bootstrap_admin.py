import os

from django.contrib.auth import get_user_model, password_validation
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Create an initial admin from temporary bootstrap environment variables."

    def handle(self, *args, **options):
        email = os.environ.get("BOOTSTRAP_ADMIN_EMAIL", "").strip()
        full_name = os.environ.get("BOOTSTRAP_ADMIN_FULL_NAME", "").strip()
        password = os.environ.get("BOOTSTRAP_ADMIN_PASSWORD", "")
        if not email:
            self.stdout.write("No bootstrap admin email configured; skipping.")
            return
        if not full_name or not password:
            raise CommandError("BOOTSTRAP_ADMIN_FULL_NAME and BOOTSTRAP_ADMIN_PASSWORD are required.")

        User = get_user_model()
        if User.objects.filter(email__iexact=email).exists():
            self.stdout.write("An account with the bootstrap email already exists; no changes made.")
            return

        user = User(email=email, full_name=full_name)
        try:
            password_validation.validate_password(password, user=user)
        except ValidationError as exc:
            raise CommandError("Bootstrap password rejected: " + " ".join(exc.messages)) from exc

        User.objects.create_superuser(email=email, password=password, full_name=full_name)
        self.stdout.write("Bootstrap admin created. Remove the bootstrap environment variables and redeploy.")