from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

from django.conf import settings
from django.db import models
from django.db.models import Q

_posting_authorized = ContextVar("nairaflow_ledger_posting", default=False)


def _check(condition, name):
    try:
        return models.CheckConstraint(condition=condition, name=name)
    except TypeError:
        return models.CheckConstraint(check=condition, name=name)


@contextmanager
def ledger_posting():
    token = _posting_authorized.set(True)
    try:
        yield
    finally:
        _posting_authorized.reset(token)


class ImmutableQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise RuntimeError("ledger journal records are immutable")

    def delete(self):
        raise RuntimeError("ledger journal records are immutable")

    def bulk_create(self, objs, **kwargs):
        raise RuntimeError("ledger journal records must be posted through LedgerService")

    def bulk_update(self, objs, fields, **kwargs):
        raise RuntimeError("ledger journal records are immutable")


ImmutableManager = models.Manager.from_queryset(ImmutableQuerySet)


class Account(models.Model):
    class Type(models.TextChoices):
        ASSET = "asset", "Asset"
        LIABILITY = "liability", "Liability"
        EQUITY = "equity", "Equity"
        REVENUE = "revenue", "Revenue"
        EXPENSE = "expense", "Expense"

    class Kind(models.TextChoices):
        CUSTOMER_WALLET = "customer_wallet", "Customer wallet"
        OPERATIONAL_FLOAT = "operational_float", "Operational float"
        PAYOUT_SUSPENSE = "payout_suspense", "Payout suspense"
        COMMISSION = "commission", "Commission"
        GENERAL = "general", "General"

    class Currency(models.TextChoices):
        NGN = "NGN", "Nigerian naira"

    code = models.CharField(max_length=64, unique=True)
    name = models.CharField(max_length=120)
    type = models.CharField(max_length=12, choices=Type.choices)
    kind = models.CharField(max_length=24, choices=Kind.choices, default=Kind.GENERAL)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="ledger_accounts",
    )
    currency = models.CharField(max_length=3, choices=Currency.choices, default=Currency.NGN)
    cached_balance = models.BigIntegerField(default=0, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["code"]
        constraints = [
            _check(Q(cached_balance__gte=0) | ~Q(kind="customer_wallet"), "ledger_wallet_balance_nonnegative"),
            _check(
                ~Q(kind="customer_wallet") | Q(type="liability"),
                "ledger_wallet_is_liability",
            ),
            _check(
                Q(kind="customer_wallet", owner__isnull=False) | ~Q(kind="customer_wallet"),
                "ledger_wallet_has_owner",
            ),
        ]

    @property
    def normal_balance(self) -> str:
        return "debit" if self.type in (self.Type.ASSET, self.Type.EXPENSE) else "credit"

    def __str__(self):
        return f"{self.code} ({self.name})"


class JournalEntry(models.Model):
    objects = ImmutableManager()

    reference = models.CharField(max_length=128, unique=True)
    transaction_type = models.CharField(max_length=40)
    description = models.CharField(max_length=255, blank=True, default="")
    metadata = models.JSONField(default=dict, blank=True)
    reverses = models.OneToOneField(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reversal",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("journal entries are immutable")
        if not _posting_authorized.get():
            raise RuntimeError("journal entries must be created through LedgerService")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("journal entries are immutable")

    def __str__(self):
        return self.reference


class JournalLine(models.Model):
    objects = ImmutableManager()

    class Direction(models.TextChoices):
        DEBIT = "debit", "Debit"
        CREDIT = "credit", "Credit"

    entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT, related_name="lines")
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="journal_lines")
    direction = models.CharField(max_length=6, choices=Direction.choices)
    amount = models.BigIntegerField()
    balance_after = models.BigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        indexes = [
            models.Index(fields=["account", "created_at"], name="ledger_line_acct_date_idx"),
            models.Index(fields=["entry", "account"], name="ledger_line_entry_acct_idx"),
        ]
        constraints = [_check(Q(amount__gt=0), "ledger_line_amount_positive")]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise RuntimeError("journal lines are immutable")
        if not _posting_authorized.get():
            raise RuntimeError("journal lines must be created through LedgerService")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise RuntimeError("journal lines are immutable")
