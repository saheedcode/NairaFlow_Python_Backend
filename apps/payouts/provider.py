from __future__ import annotations

import http.client
import json
import re
import urllib.parse

from django.conf import settings

from apps.payments.models import ProviderSetting

from .exceptions import PayoutConfigurationError, ProviderOutcomeUnknown, ProviderRejected

_REFERENCE_RE = re.compile(r"^[a-z0-9_-]{16,50}$")
_MAX_RESPONSE_BYTES = 1_000_000


class PaystackClient:
    def __init__(self, secret_key: str):
        self._secret_key = secret_key

    def _request(self, method: str, path: str, *, params=None, payload=None):
        query = urllib.parse.urlencode(params or {})
        request_path = path + (f"?{query}" if query else "")
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8") if payload is not None else None
        connection = http.client.HTTPSConnection("api.paystack.co", timeout=12)
        try:
            connection.request(
                method,
                request_path,
                body=body,
                headers={
                    "Authorization": f"Bearer {self._secret_key}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
            )
            response = connection.getresponse()
            raw = response.read(_MAX_RESPONSE_BYTES + 1)
            if response.status >= 400:
                if response.status == 404:
                    raise ProviderRejected(404, "provider_reference_not_found")
                raise ProviderRejected(response.status)
        except (http.client.HTTPException, TimeoutError, OSError):
            raise ProviderOutcomeUnknown from None
        finally:
            connection.close()

        if len(raw) > _MAX_RESPONSE_BYTES:
            raise ProviderOutcomeUnknown
        try:
            result = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ProviderOutcomeUnknown from None
        if not isinstance(result, dict) or result.get("status") is not True:
            raise ProviderRejected(502)
        data = result.get("data")
        if data is None:
            return result
        if not isinstance(data, dict) and not isinstance(data, list):
            raise ProviderOutcomeUnknown
        return result

    def list_banks(self) -> list[dict]:
        banks = []
        cursor = None
        for _ in range(10):
            params = {"country": "nigeria", "use_cursor": "true", "perPage": 100}
            if cursor:
                params["next"] = cursor
            result = self._request("GET", "/bank", params=params)
            data = result.get("data")
            if not isinstance(data, list):
                raise ProviderOutcomeUnknown
            banks.extend(
                row
                for row in data
                if isinstance(row, dict) and isinstance(row.get("code"), str) and isinstance(row.get("name"), str)
            )
            meta = result.get("meta")
            cursor = meta.get("next") if isinstance(meta, dict) else None
            if not cursor:
                return banks
        raise ProviderOutcomeUnknown

    def resolve_account(self, account_number: str, bank_code: str) -> dict:
        result = self._request(
            "GET",
            "/bank/resolve",
            params={"account_number": account_number, "bank_code": bank_code},
        )
        data = result.get("data")
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("account_name"), str)
            or not isinstance(data.get("account_number"), str)
        ):
            raise ProviderOutcomeUnknown
        return data

    def create_recipient(self, *, name: str, account_number: str, bank_code: str) -> dict:
        result = self._request(
            "POST",
            "/transferrecipient",
            payload={
                "type": "nuban",
                "name": name,
                "account_number": account_number,
                "bank_code": bank_code,
                "currency": "NGN",
            },
        )
        data = result.get("data")
        if not isinstance(data, dict) or not isinstance(data.get("recipient_code"), str):
            raise ProviderOutcomeUnknown
        return data

    def initiate_transfer(self, *, amount_kobo: int, recipient_code: str, reference: str, reason: str) -> dict:
        if not _REFERENCE_RE.fullmatch(reference):
            raise ValueError("provider reference format is invalid")
        result = self._request(
            "POST",
            "/transfer",
            payload={
                "source": "balance",
                "amount": amount_kobo,
                "recipient": recipient_code,
                "reference": reference,
                "reason": reason,
                "currency": "NGN",
            },
        )
        data = result.get("data")
        if not isinstance(data, dict):
            raise ProviderOutcomeUnknown
        return data

    def verify_transfer(self, reference: str) -> dict:
        if not _REFERENCE_RE.fullmatch(reference):
            raise ValueError("provider reference format is invalid")
        result = self._request("GET", f"/transfer/verify/{urllib.parse.quote(reference, safe='')}")
        data = result.get("data")
        if not isinstance(data, dict):
            raise ProviderOutcomeUnknown
        return data


def get_paystack_client() -> PaystackClient:
    provider = ProviderSetting.objects.filter(provider="paystack", product="bank_payouts").first()
    if provider is None or not provider.is_enabled:
        raise PayoutConfigurationError("Paystack bank payouts are disabled.")

    secret_key = settings.PAYSTACK_SECRET_KEY
    if not secret_key:
        raise PayoutConfigurationError("PAYSTACK_SECRET_KEY is required for bank payouts.")
    if provider.is_sandbox and not secret_key.startswith("sk_test_"):
        raise PayoutConfigurationError("The Paystack sandbox setting requires a test secret key.")
    if not provider.is_sandbox and not secret_key.startswith("sk_live_"):
        raise PayoutConfigurationError("The Paystack live setting requires a live secret key.")
    return PaystackClient(secret_key)
