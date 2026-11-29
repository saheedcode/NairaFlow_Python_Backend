"""Wallet services (Part 19): creation, limits snapshot, daily outflow, freeze/unfreeze."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

from django.contrib.auth import get_user_model
from django.db import models, transaction
from django.db.models import Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.ledger.models import Account, JournalLine

from .formatting import lagos_day_bounds
from .models import Wallet, WalletStatusEvent

logger = logging.getLogger(__name__)

WALLET_ROLES = {"customer", "merchant", "agent"}


class WalletStateError(Exception):
    """The requested wallet status change is not allowed."""


def wallet_account_code(user) -> str:
    # Deliberately different from the "WALLET-" codes some earlier tests create by hand.
    return f"WLT-{user.pk}"


def ensure_wallet(user) -> Wallet:
    """Create the user's wallet and its ledger liability account if missing. Idempotent and race-safe."""
    with transaction.atomic():
        account, _ = Account.objects.get_or_create(
            code=wallet_account_code(user),
            defaults={
                "name": f"Customer wallet {user.pk}",  # no email/phone in ledger names
                "type": "liability",
                "kind": Account.Kind.CUSTOMER_WALLET,
                "owner": user,
                "currency": Account.Currency.NGN,
            },
        )
        if (
            account.type != Account.Type.LIABILITY
            or account.kind != Account.Kind.CUSTOMER_WALLET
            or account.owner_id != user.pk
            or account.currency != Account.Currency.NGN
        ):
            raise WalletStateError("the wallet ledger account does not match the customer")
        wallet, _ = Wallet.objects.get_or_create(user=user, defaults={"ledger_account": account, "currency": account.currency})
        if wallet.ledger_account_id != account.pk or wallet.currency != Account.Currency.NGN:
            raise WalletStateError("the existing wallet does not match its ledger account")
    return wallet


# --------------------------------------------------------------------------- limits and usage
@dataclass(frozen=True)
class WalletLimits:
    tier: Optional[int] = None
    daily_limit: Optional[int] = None  # kobo; None = unlimited / not configured
    max_balance: Optional[int] = None
    per_transaction: Optional[int] = None


def get_limits(user) -> WalletLimits:
    """The user's KYC tier limits (Part 21). Staff roles, which have no wallet, get all-None."""
    from apps.kyc.services import get_limits_for_user  # local import: kyc depends on wallets, not the reverse

    return get_limits_for_user(user)


def daily_outflow_kobo(wallet: Wallet, now=None) -> int:
    """Money that left the wallet during the current Africa/Lagos day, net of same-day reversals.

    Computed from the journal (debits minus reversal credits, never below zero). Part 21's
    LimitService becomes the authority for enforcement; this is for display.
    """
    start, end = lagos_day_bounds(now or timezone.now())
    todays = JournalLine.objects.filter(account_id=wallet.ledger_account_id, created_at__gte=start, created_at__lt=end)
    zero = models.BigIntegerField()
    out = todays.filter(direction="debit").aggregate(t=Coalesce(Sum("amount"), 0, output_field=zero))["t"]
    back = todays.filter(direction="credit", entry__reverses__isnull=False).aggregate(
        t=Coalesce(Sum("amount"), 0, output_field=zero)
    )["t"]
    return max(0, int(out) - int(back))


def remaining_daily_limit(limits: WalletLimits, outflow: int) -> Optional[int]:
    return None if limits.daily_limit is None else max(0, limits.daily_limit - outflow)


# --------------------------------------------------------------------------- freeze / unfreeze
def _lock(wallet: Wallet):
    locked = Wallet.objects.select_for_update().get(pk=wallet.pk)
    user = get_user_model().objects.select_for_update().get(pk=locked.user_id)
    return locked, user


def _record(wallet: Wallet, old: str, new: str, reason: str, actor) -> None:
    WalletStatusEvent.objects.create(wallet=wallet, from_status=old, to_status=new, reason=reason[:255], actor=actor)
    logger.info("wallet status changed", extra={"wallet_id": str(wallet.id), "from": old, "to": new})


def freeze_wallet(wallet: Wallet, *, reason: str, actor=None) -> Wallet:
    """Freeze the wallet AND the user (the ledger refuses debits for frozen users). Idempotent."""
    if not reason or not reason.strip():
        raise WalletStateError("a reason is required to freeze a wallet")
    with transaction.atomic():
        wallet, user = _lock(wallet)
        if wallet.status == Wallet.Status.CLOSED:
            raise WalletStateError("a closed wallet cannot be frozen")
        if wallet.status == Wallet.Status.FROZEN and user.is_frozen:
            return wallet  # already frozen: no second event
        old = wallet.status
        wallet.status = Wallet.Status.FROZEN
        wallet.save(update_fields=["status", "updated_at"])
        user.is_frozen = True
        user.frozen_reason = reason[:255]
        user.save(update_fields=["is_frozen", "frozen_reason"])
        _record(wallet, old, wallet.status, reason, actor)
    return wallet


def unfreeze_wallet(wallet: Wallet, *, reason: str, actor=None) -> Wallet:
    if not reason or not reason.strip():
        raise WalletStateError("a reason is required to unfreeze a wallet")
    with transaction.atomic():
        wallet, user = _lock(wallet)
        if wallet.status == Wallet.Status.CLOSED:
            raise WalletStateError("a closed wallet cannot be unfrozen")
        if wallet.status == Wallet.Status.ACTIVE and not user.is_frozen:
            return wallet  # nothing to do
        old = wallet.status
        wallet.status = Wallet.Status.ACTIVE
        wallet.save(update_fields=["status", "updated_at"])
        user.is_frozen = False
        user.frozen_reason = ""
        user.save(update_fields=["is_frozen", "frozen_reason"])
        _record(wallet, old, wallet.status, reason, actor)
    return wallet
