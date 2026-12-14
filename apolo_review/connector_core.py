"""Enforce scopes independent of tool discovery or prompt instructions."""
import hashlib
import hmac
import re

from advanced import validate_patch
from review_api import ApiError, ID_RE, parse_update


class FinanceConnector:
    def __init__(self, store, *, read_scope, write_scope=None, grants=None):
        if not isinstance(read_scope, str) or not re.fullmatch(r"[a-f0-9]{64}", read_scope):
            raise ValueError("The pilot requires exactly one read record")
        if write_scope is not None and not hmac.compare_digest(read_scope, write_scope):
            raise ValueError("Write scope must match pilot read scope")
        self.store, self.scope, self.writable, self.grants = store, read_scope, write_scope is not None, grants

    def check_id(self, mid):
        if not isinstance(mid, str) or not ID_RE.fullmatch(mid):
            raise ApiError(400, "invalid_gmail_message_id")
        if not hmac.compare_digest(hashlib.sha256(mid.encode()).hexdigest(), self.scope):
            raise ApiError(404, "transaction_not_found")

    def lookup(self, mid):
        self.check_id(mid)
        return self.store.lookup(mid)

    def review(self, mid, version, changes, actor):
        self.check_id(mid)
        if not self.writable:
            raise ApiError(403, "review_disabled")
        version, changes = parse_update({"gmailMessageId": mid, "version": version, "review": changes})
        return self.store.review(mid, version, changes, actor)

    def advanced_preview(self, mid, changes):
        self.check_id(mid)
        return self.store.advanced_preview(mid, validate_patch(changes))

    def advanced_apply(self, mid, version, changes, approval, actor):
        self.check_id(mid)
        if not self.writable or self.grants is None:
            raise ApiError(403, "advanced_write_disabled")
        if not isinstance(version, str) or not 1 <= len(version) <= 128:
            raise ApiError(400, "version_required")
        changes = validate_patch(changes)
        jti = self.grants.check(approval, actor=actor, mid=mid, version=version, changes=changes)
        return self.store.advanced_apply(mid, version, changes, actor, jti)
