from __future__ import annotations

from django.db import IntegrityError, transaction

from .exceptions import (
    AccountFrozenError,
    DuplicateReferenceError,
    InsufficientFundsError,
    InvalidPostingError,
)
from .models import Account, JournalEntry, JournalLine, ledger_posting


def _positive_kobo(amount) -> int:
    if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
        raise InvalidPostingError("amount must be a positive integer number of kobo")
    return amount


def _posting_signature(transaction_type, description, metadata, lines, reverses):
    return (
        transaction_type,
        description or "",
        metadata or {},
        reverses.pk if reverses else None,
        tuple((account.pk, direction, amount) for account, direction, amount in lines),
    )


def _entry_signature(entry):
    return (
        entry.transaction_type,
        entry.description,
        entry.metadata,
        entry.reverses_id,
        tuple((line.account_id, line.direction, line.amount) for line in entry.lines.order_by("id")),
    )


class LedgerService:
    @staticmethod
    def post(
        reference: str,
        transaction_type: str,
        lines: list[tuple[Account, str, int]],
        *,
        description: str = "",
        metadata: dict | None = None,
        reverses: JournalEntry | None = None,
        minimum_balances: dict[Account, int] | None = None,
    ) -> JournalEntry:
        if not isinstance(reference, str) or not reference.strip():
            raise InvalidPostingError("reference is required")
        if not isinstance(transaction_type, str) or not transaction_type.strip():
            raise InvalidPostingError("transaction_type is required")
        if reference != reference.strip() or len(reference) > 128:
            raise InvalidPostingError("reference must be trimmed and no longer than 128 characters")
        if transaction_type != transaction_type.strip() or len(transaction_type) > 40:
            raise InvalidPostingError("transaction_type must be trimmed and no longer than 40 characters")
        if not isinstance(description, str) or len(description) > 255:
            raise InvalidPostingError("description must be a string no longer than 255 characters")
        if reverses is not None and (not isinstance(reverses, JournalEntry) or reverses.pk is None):
            raise InvalidPostingError("reverses must reference a saved journal entry")
        if not isinstance(lines, list | tuple):
            raise InvalidPostingError("lines must be a list or tuple of postings")
        if len(lines) < 2:
            raise InvalidPostingError("a journal entry requires at least two lines")
        if metadata is not None and not isinstance(metadata, dict):
            raise InvalidPostingError("metadata must be an object")
        if minimum_balances is not None and not isinstance(minimum_balances, dict):
            raise InvalidPostingError("minimum_balances must map accounts to required cached balances")

        normalized = []
        totals = {}
        for account, direction, raw_amount in lines:
            amount = _positive_kobo(raw_amount)
            if direction not in (JournalLine.Direction.DEBIT, JournalLine.Direction.CREDIT):
                raise InvalidPostingError("direction must be debit or credit")
            if not isinstance(account, Account) or account.pk is None:
                raise InvalidPostingError("every posting account must already exist")
            normalized.append((account, direction, amount))
            debit, credit = totals.setdefault(account.currency, [0, 0])
            totals[account.currency] = [
                debit + (amount if direction == JournalLine.Direction.DEBIT else 0),
                credit + (amount if direction == JournalLine.Direction.CREDIT else 0),
            ]
        if any(debit != credit for debit, credit in totals.values()):
            raise InvalidPostingError("journal entry must balance separately in every currency")

        required_balances = {}
        for account, minimum in (minimum_balances or {}).items():
            required = _positive_kobo(minimum)
            if not isinstance(account, Account) or account.pk is None:
                raise InvalidPostingError("a minimum balance check requires a saved account")
            if not any(
                line_account.pk == account.pk and direction == JournalLine.Direction.DEBIT
                for line_account, direction, _ in normalized
            ):
                raise InvalidPostingError("a minimum balance check requires a debit posting for that account")
            required_balances[account.pk] = required

        metadata = metadata or {}
        proposed = _posting_signature(transaction_type, description, metadata, normalized, reverses)
        with transaction.atomic():
            existing = JournalEntry.objects.filter(reference=reference).first()
            if existing:
                if proposed != _entry_signature(existing):
                    raise DuplicateReferenceError("reference already exists with a different posting")
                return existing

            account_ids = sorted({account.pk for account, _, _ in normalized})
            locked_accounts = {
                account.pk: account
                for account in Account.objects.select_for_update()
                .select_related("owner")
                .filter(pk__in=account_ids)
                .order_by("pk")
            }
            if len(locked_accounts) != len(account_ids):
                raise InvalidPostingError("a posting account no longer exists")
            for account_id, minimum in required_balances.items():
                if locked_accounts[account_id].cached_balance < minimum:
                    raise InsufficientFundsError("account has insufficient available balance")

            # Recheck under the account locks so concurrent retries do not post twice.
            existing = JournalEntry.objects.filter(reference=reference).first()
            if existing:
                if proposed != _entry_signature(existing):
                    raise DuplicateReferenceError("reference already exists with a different posting")
                return existing

            running = {pk: account.cached_balance for pk, account in locked_accounts.items()}
            for account, direction, amount in normalized:
                locked = locked_accounts[account.pk]
                if direction == JournalLine.Direction.DEBIT and locked.kind == Account.Kind.CUSTOMER_WALLET:
                    if locked.owner.is_frozen:
                        raise AccountFrozenError("debits are disabled for a frozen customer")
                sign = 1 if (direction == locked.normal_balance) else -1
                next_balance = running[locked.pk] + sign * amount
                if locked.kind == Account.Kind.CUSTOMER_WALLET and next_balance < 0:
                    raise InsufficientFundsError("customer wallet has insufficient funds")
                running[locked.pk] = next_balance

            try:
                with transaction.atomic():
                    with ledger_posting():
                        entry = JournalEntry.objects.create(
                            reference=reference,
                            transaction_type=transaction_type,
                            description=description,
                            metadata=metadata,
                            reverses=reverses,
                        )
                        running = {pk: account.cached_balance for pk, account in locked_accounts.items()}
                        for account, direction, amount in normalized:
                            locked = locked_accounts[account.pk]
                            sign = 1 if direction == locked.normal_balance else -1
                            running[locked.pk] += sign * amount
                            JournalLine.objects.create(
                                entry=entry,
                                account=locked,
                                direction=direction,
                                amount=amount,
                                balance_after=running[locked.pk],
                            )
                    for account_id, balance in running.items():
                        Account.objects.filter(pk=account_id).update(cached_balance=balance)
            except IntegrityError:
                existing = JournalEntry.objects.filter(reference=reference).first()
                if existing and proposed == _entry_signature(existing):
                    return existing
                if existing:
                    raise DuplicateReferenceError("reference already exists with a different posting") from None
                raise
            return entry


def _system_account(code: str) -> Account:
    try:
        return Account.objects.get(code=code)
    except Account.DoesNotExist as exc:
        raise InvalidPostingError(f"system account {code} is not seeded") from exc


def credit_customer_from_settlement(account: Account, amount: int, *, reference: str) -> JournalEntry:
    return LedgerService.post(
        reference,
        "wallet_funding",
        [
            (_system_account("SYS-OPERATIONAL-FLOAT"), JournalLine.Direction.DEBIT, amount),
            (account, JournalLine.Direction.CREDIT, amount),
        ],
        description="Wallet funding settlement",
    )


def credit_platform_commission_from_settlement(amount: int, *, reference: str) -> JournalEntry:
    return LedgerService.post(
        reference,
        "commission_settlement",
        [
            (_system_account("SYS-OPERATIONAL-FLOAT"), JournalLine.Direction.DEBIT, amount),
            (_system_account("SYS-COMMISSION-AVAILABLE"), JournalLine.Direction.CREDIT, amount),
        ],
        description="Settled platform commission",
    )


def debit_customer_to_suspense(account: Account, amount: int, *, reference: str) -> JournalEntry:
    return LedgerService.post(
        reference,
        "wallet_withdrawal",
        [
            (account, JournalLine.Direction.DEBIT, amount),
            (_system_account("SYS-PAYOUT-SUSPENSE"), JournalLine.Direction.CREDIT, amount),
        ],
        description="Wallet payout reservation",
    )


def reverse_entry(entry: JournalEntry) -> JournalEntry:
    original = JournalEntry.objects.prefetch_related("lines__account").get(pk=entry.pk)
    existing = JournalEntry.objects.filter(reverses=original).first()
    if existing:
        return existing
    original_lines = list(original.lines.all())
    if not original_lines:
        raise InvalidPostingError("an empty journal entry cannot be reversed")
    lines = [
        (
            line.account,
            JournalLine.Direction.CREDIT if line.direction == JournalLine.Direction.DEBIT else JournalLine.Direction.DEBIT,
            line.amount,
        )
        for line in original_lines
    ]
    return LedgerService.post(
        f"REV:{original.reference}",
        "reversal",
        lines,
        description=f"Reversal of {original.reference}"[:255],
        reverses=original,
    )
