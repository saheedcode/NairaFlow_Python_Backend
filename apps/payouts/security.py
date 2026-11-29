from __future__ import annotations

import hashlib
import hmac
import re
import time

from django.conf import settings

_SIGNATURE_RE = re.compile(r"^[0-9a-f]{128}$")
_KEY_ID_RE = re.compile(r"^whk_[A-Za-z0-9_-]+$")


def request_fingerprint(value: str) -> str:
    return hmac.new(settings.SECRET_KEY.encode("utf-8"), value.encode("utf-8"), hashlib.sha256).hexdigest()


def mask_account_name(value: str) -> str:
    return " ".join(f"{word[0]}***" for word in value.split() if word)


def normalize_name(value: str) -> str:
    return " ".join(value.casefold().split())


def _webhook_key_map() -> dict[str, str]:
    keys = {}
    for pair in settings.PAYSTACK_WEBHOOK_SIGNING_KEYS:
        key_id, separator, secret = pair.partition(":")
        if separator and _KEY_ID_RE.fullmatch(key_id) and secret.startswith("whsec_"):
            keys[key_id] = secret
    return keys


def verify_paystack_signature(raw_body: bytes, headers, *, now: int | None = None) -> bool:
    signed_header = headers.get("Paystack-Signature")
    current_time = int(time.time()) if now is None else now
    if signed_header:
        values = {}
        signatures = []
        for component in signed_header.split(","):
            name, separator, value = component.strip().partition("=")
            if not separator:
                continue
            if name == "v1":
                signatures.append(value)
            elif name == "t":
                values["timestamp"] = value
        try:
            timestamp = int(values["timestamp"])
        except (KeyError, ValueError):
            return False
        if abs(current_time - timestamp) > 300:
            return False

        key_map = _webhook_key_map()
        signed_message = str(timestamp).encode("ascii") + b"." + raw_body
        for value in signatures:
            key_id, separator, signature = value.partition(":")
            secret = key_map.get(key_id)
            if not separator or secret is None or not _SIGNATURE_RE.fullmatch(signature):
                continue
            expected = hmac.new(secret.encode("utf-8"), signed_message, hashlib.sha512).hexdigest()
            if hmac.compare_digest(expected, signature):
                return True
        return False

    legacy_signature = headers.get("X-Paystack-Signature", "")
    secret_key = settings.PAYSTACK_SECRET_KEY
    if not secret_key or not _SIGNATURE_RE.fullmatch(legacy_signature):
        return False
    expected = hmac.new(secret_key.encode("utf-8"), raw_body, hashlib.sha512).hexdigest()
    return hmac.compare_digest(expected, legacy_signature)
