from rest_framework.exceptions import APIException


class PayoutConfigurationError(APIException):
    status_code = 503
    default_detail = "Bank payouts are not configured."
    default_code = "payouts_not_configured"


class PayoutUnavailable(APIException):
    status_code = 503
    default_detail = "The payout provider is temporarily unavailable."
    default_code = "payout_provider_unavailable"


class PayoutConflict(APIException):
    status_code = 409
    default_detail = "This idempotency key was already used for a different request."
    default_code = "idempotency_conflict"


class PayoutBalanceError(APIException):
    status_code = 409
    default_detail = "The available balance is insufficient."
    default_code = "insufficient_payout_balance"


class PayoutNotAllowed(APIException):
    status_code = 403
    default_detail = "This payout operation is not allowed."
    default_code = "payout_not_allowed"


class ProviderRejected(Exception):
    def __init__(self, status_code: int, code: str = "provider_rejected"):
        self.status_code = status_code
        self.code = code
        super().__init__(code)


class ProviderOutcomeUnknown(Exception):
    pass
