"""Limit violations (Part 21). APIExceptions, so a money endpoint can simply let them propagate and Part 3's
handler renders the standard error format. 403 = understood but refused by policy; `code` tells the client why."""

from rest_framework.exceptions import APIException


class LimitExceeded(APIException):
    status_code = 403
    default_code = "limit_exceeded"
    default_detail = "This transaction exceeds a limit on your account."

    def __init__(self, detail=None, *, extra=None):
        super().__init__(detail or self.default_detail, self.default_code)
        self.extra = extra or {}  # machine-readable numbers (kobo) for the client / error `details`


class BelowMinimumAmount(LimitExceeded):
    default_code = "below_minimum_amount"
    default_detail = "The amount is below the minimum allowed for this transaction."


class PerTransactionLimitExceeded(LimitExceeded):
    default_code = "per_transaction_limit_exceeded"
    default_detail = "The amount is above the maximum allowed for a single transaction."


class DailyLimitExceeded(LimitExceeded):
    default_code = "daily_limit_exceeded"
    default_detail = "This would exceed your daily transaction limit. Upgrade your KYC tier for a higher limit."


class DailyCountExceeded(LimitExceeded):
    default_code = "daily_count_exceeded"
    default_detail = "You have reached the number of transactions allowed per day."


class MaxBalanceExceeded(LimitExceeded):
    default_code = "max_balance_exceeded"
    default_detail = "This would take the wallet above the maximum balance for your KYC tier."
