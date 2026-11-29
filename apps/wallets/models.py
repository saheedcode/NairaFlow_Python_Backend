from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.ledger.models import Account


def _check(condition, name):
    try:
        return models.CheckConstraint(condition=condition, name=name)
    except TypeError:
        return models.CheckConstraint(check=condition, name=name)


class Wallet(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        FROZEN = "frozen", "Frozen"
        CLOSED = "closed", "Closed"

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="wallet")
    ledger_account = models.OneToOneField(Account, on_delete=models.PROTECT, related_name="wallet")
    currency = models.CharField(max_length=3, choices=Account.Currency.choices, default=Account.Currency.NGN)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.ACTIVE)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            _check(Q(status__in=["active", "frozen", "closed"]), "wallet_status_valid"),
            _check(Q(currency="NGN"), "wallet_currency_ngn"),
        ]

    @property
    def balance(self) -> int:
        return self.ledger_account.cached_balance

    def __str__(self):
        return f"Wallet {self.pk}"


class WalletStatusEvent(models.Model):
    wallet = models.ForeignKey(Wallet, on_delete=models.PROTECT, related_name="status_events")
    from_status = models.CharField(max_length=8, choices=Wallet.Status.choices)
    to_status = models.CharField(max_length=8, choices=Wallet.Status.choices)
    reason = models.CharField(max_length=255)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="wallet_status_events",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]
        constraints = [
            _check(Q(from_status__in=[choice for choice, _ in Wallet.Status.choices]), "wallet_event_from_status_valid"),
            _check(Q(to_status__in=[choice for choice, _ in Wallet.Status.choices]), "wallet_event_to_status_valid"),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("wallet status events are append-only")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("wallet status events are append-only")
