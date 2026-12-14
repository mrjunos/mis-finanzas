"""Validate bounded corrections authorized by an independent owner signer."""
import base64
import binascii
import json
import time
from datetime import date

from review_api import ApiError, ID_RE


APPROVAL_CONTEXT = b"mis-finanzas-advanced-adjustment-v1\x00"
MAX_GRANT_SECONDS = 600
SCALAR_FIELDS = ("amount", "date")


def validate_patch(changes):
    if not isinstance(changes, dict) or not changes or not changes.keys() <= set(SCALAR_FIELDS):
        raise ApiError(400, "unsupported_advanced_fields")
    if "amount" in changes:
        value = changes["amount"]
        if type(value) is not int or not 0 < value <= 999_999_999_999:
            raise ApiError(422, "invalid_cop_amount")
    if "date" in changes:
        value = changes["date"]
        try:
            if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
                raise ValueError
        except ValueError:
            raise ApiError(422, "invalid_transaction_date") from None
    return changes.copy()


def plan_for(data, changes):
    changes = validate_patch(changes)
    if data.get("type") not in ("debit", "credit") or data.get("isTransfer"):
        raise ApiError(409, "unsupported_transaction_type")
    if "amount" in changes and data.get("currency") != "COP":
        raise ApiError(422, "only_cop_amounts_supported")
    return {key: value for key, value in changes.items() if data.get(key) != value}


def decode_segment(value):
    if not value or any(c not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_" for c in value):
        raise ValueError("Invalid grant encoding")
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


class OwnerGrants:
    """Verifier only: the signing key is never loaded by the connector."""

    def __init__(self, verify_signature, *, audience, clock=time.time):
        self.verify_signature, self.audience, self.clock = verify_signature, audience, clock

    def check(self, grant, *, actor, mid, version, changes):
        try:
            if not isinstance(grant, str) or len(grant) > 4096:
                raise ValueError
            body, signature = grant.split(".")
            raw = decode_segment(body)
            self.verify_signature(decode_segment(signature), APPROVAL_CONTEXT + raw)
            claims = json.loads(raw)
            expected = {"aud": self.audience, "actor": actor, "mid": mid, "version": version,
                        "changes": changes, "operation": "correct_existing_ledger_record"}
            if not isinstance(claims, dict) or set(claims) != expected.keys() | {"jti", "iat", "exp"}:
                raise ValueError
            validate_patch(claims["changes"])
            if any(claims[k] != value for k, value in expected.items()):
                raise ValueError
            jti, issued, expires = claims["jti"], claims["iat"], claims["exp"]
            now = self.clock()
            if not (isinstance(jti, str) and ID_RE.fullmatch(jti)
                    and type(issued) is int and type(expires) is int
                    and issued <= now < expires <= issued + MAX_GRANT_SECONDS):
                raise ValueError
        except (ValueError, UnicodeError, binascii.Error, RecursionError, ApiError):
            raise ApiError(403, "owner_approval_invalid") from None
        return jti


def ed25519_verifier(pem):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from cryptography.hazmat.primitives.serialization import load_pem_public_key

    public = load_pem_public_key(pem)
    if not isinstance(public, Ed25519PublicKey):
        raise ValueError("Ed25519 approval key required")

    def verify(signature, data):
        try:
            public.verify(signature, data)
        except InvalidSignature:
            raise ValueError("Invalid approval") from None
    return verify
