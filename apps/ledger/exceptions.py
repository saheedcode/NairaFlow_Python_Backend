class LedgerError(Exception):
    """Base exception for rejected ledger operations."""


class AccountFrozenError(LedgerError):
    """A debit was attempted against a frozen customer account."""


class InsufficientFundsError(LedgerError):
    """A debit would make a customer wallet balance negative."""


class DuplicateReferenceError(LedgerError):
    """A ledger reference was reused with a different posting."""


class InvalidPostingError(LedgerError):
    """A posting is invalid or does not balance."""
