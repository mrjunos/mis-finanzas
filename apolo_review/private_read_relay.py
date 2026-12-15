"""Forward fixed ledger operations through a keyless private service identity."""
import hashlib
import hmac
import json
import math
import re
import time
from urllib.parse import urlsplit

from advanced import validate_patch
from review_api import READ_CONTEXTS, READ_TYPES, ApiError, ID_RE, parse_update, safe_account_label

IMPORTED_ID_RE = re.compile(r"[0-9a-f]{12,32}")
SAFE_ERRORS = {
    "transaction_not_found", "review_disabled", "version_mismatch", "invalid_review_fields",
    "invalid_review_value", "version_required", "unknown_category", "unknown_subcategory",
    "transfer_needs_manual_review", "account_needs_review", "unsupported_status_transition",
    "category_config_unavailable", "temporarily_unavailable", "advanced_write_disabled",
    "unsupported_advanced_fields", "invalid_cop_amount", "invalid_transaction_date",
    "unsupported_transaction_type", "only_cop_amounts_supported", "no_changes_to_apply",

}


class PrivateReadRelay:
    def __init__(self, *, endpoint, audience, scope=None, until=None, post, mint, clock=time.time,
                 imported=False, allow_review=False, allow_advanced=False):
        target = urlsplit(endpoint)
        if (target.scheme != "https" or not target.netloc.endswith(".run.app")
                or target.path != "/mcp" or target.port is not None or target.username
                or target.query or target.fragment):
            raise ValueError("Expected an exact private Cloud Run MCP endpoint")
        if not audience or (not imported and (not scope or not re.fullmatch(r"[a-f0-9]{64}", scope)
                                               or until is None)):
            raise ValueError("An exact lookup scope and identity audience are required")
        if imported and (scope is not None or until is not None):
            raise ValueError("Imported access must not silently override pilot scope")
        if allow_review and not imported:
            raise ValueError("This relay permits only read operations in single-record mode")
        self.endpoint, self.audience, self.scope = endpoint, audience, scope
        self.until, self.post, self.mint, self.clock = until, post, mint, clock
        if allow_advanced and not allow_review:
            raise ValueError("Advanced corrections require the separate normal correction gate")
        self.imported, self.allow_review, self.allow_advanced = imported, allow_review, allow_advanced

    def _check(self, mid):
        if not isinstance(mid, str) or not ID_RE.fullmatch(mid):
            raise ApiError(404, "transaction_not_found")
        if self.imported:
            if not IMPORTED_ID_RE.fullmatch(mid):
                raise ApiError(404, "transaction_not_found")
        else:
            if not hmac.compare_digest(self.scope, hashlib.sha256(mid.encode()).hexdigest()):
                raise ApiError(404, "transaction_not_found")
            if self.clock() >= self.until:
                raise ApiError(403, "real_read_pilot_expired")

    def _call(self, tool, arguments):
        try:
            token = self.mint(self.audience)
            response = self.post(
                self.endpoint, allow_redirects=False, timeout=(4, 9),
                headers={"Authorization": "Bearer " + token, "Accept": "application/json, text/event-stream",
                         "MCP-Protocol-Version": "2025-11-25"},
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                      "params": {"name": tool, "arguments": arguments}},
            )
            if response.status_code != 200:
                raise ValueError("Upstream call failed")
            result = response.json()["result"]
            if result.get("isError"):
                raise ValueError("Upstream rejected the call")
            data = result.get("structuredContent")
            if data is None:
                blocks = result.get("content")
                if not isinstance(blocks, list) or len(blocks) != 1 or not isinstance(blocks[0], dict):
                    raise ValueError("Invalid upstream response")
                block = blocks[0]
                raw = block.get("text")
                if block.get("type") != "text" or not isinstance(raw, str) or len(raw) > 8192:
                    raise ValueError("Invalid upstream response")
                data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("Invalid upstream response")
            if isinstance(data.get("result"), dict):
                data = data["result"]
            if data.get("ok") is False:
                status, code = data.get("status"), data.get("code")
                if status in (400, 403, 404, 409, 412, 422, 503) and code in SAFE_ERRORS:
                    raise ApiError(status, code)
                raise ValueError("Unexpected API rejection")
            return data
        except ApiError:
            raise
        except Exception:
            # Do not log credentials, identifiers, bodies, or financial data.
            raise ApiError(503, "ledger_call_temporarily_unavailable") from None

    @staticmethod
    def _projection(data):
        row = data.get("transaction")
        fields = {"title", "date", "amount", "currency", "status", "category", "subcategory"}
        if (not isinstance(row, dict) or not {"amount", "currency", "title"} <= row.keys()
                or type(row["amount"]) not in (int, float) or not math.isfinite(row["amount"])
                or not all(isinstance(row[k], str) for k in fields & row.keys() if k != "amount")):
            raise ApiError(503, "invalid_ledger_projection")
        result = {key: row[key] for key in sorted(fields & row.keys())}
        if row.get("type") in READ_TYPES:
            result["type"] = row["type"]
        if row.get("context") in READ_CONTEXTS:
            result["context"] = row["context"]
        for name in ("originAccount", "destinationAccount"):
            if label := safe_account_label(row.get(name)):
                result[name] = label
        return result

    def lookup(self, mid):
        self._check(mid)
        data = self._call("lookup_transaction", {"gmail_message_id": mid})
        version = data.get("version")
        if not isinstance(version, str) or not 1 <= len(version) <= 128:
            raise ApiError(503, "invalid_ledger_version")
        return {"synthetic": False, "read_only": True, "version": version,
                "transaction": self._projection(data)}

    def review(self, mid, version, changes):
        self._check(mid)
        if not self.allow_review:
            raise ApiError(403, "review_disabled")
        version, normalized = parse_update({"gmailMessageId": mid, "version": version, "review": changes})
        data = self._call("correct_review", {"gmail_message_id": mid, "version": version, "changes": normalized})
        if type(data.get("changed")) is not bool:
            raise ApiError(503, "invalid_ledger_review_result")
        return {"synthetic": False, "changed": data["changed"], "transaction": self._projection(data)}


    def advanced_preview(self, mid, changes):
        self._check(mid)
        if not self.allow_advanced:
            raise ApiError(403, "advanced_write_disabled")
        return self._call("preview_advanced_correction",
                          {"gmail_message_id": mid, "changes": validate_patch(changes)})

    def correct_advanced(self, mid, version, changes):
        self._check(mid)
        if not self.allow_advanced:
            raise ApiError(403, "advanced_write_disabled")
        if not isinstance(version, str) or not 1 <= len(version) <= 128:
            raise ApiError(400, "version_required")
        patch = validate_patch(changes)
        result = self._call("correct_advanced",
                            {"gmail_message_id": mid, "version": version, "changes": patch})
        if result.get("changed") is not True:
            raise ApiError(503, "invalid_ledger_review_result")
        return {"synthetic": False, "changed": True, "fields": sorted(patch)}


class PilotConnector:
    grants = None

    def __init__(self, demo, demo_id, relay=None):
        self.demo, self.demo_id, self.relay = demo, demo_id, relay
        self.writable = bool(relay and relay.allow_review)
        self.advanced_writable = bool(relay and relay.allow_advanced)

    def lookup(self, mid):
        if mid == self.demo_id or self.relay is None:
            return self.demo.lookup(mid)
        return self.relay.lookup(mid)

    def review(self, mid, version, changes, actor):
        if not self.writable or mid == self.demo_id:
            raise ApiError(403, "review_disabled")
        return self.relay.review(mid, version, changes)

    def advanced_preview(self, mid, changes):
        if mid == self.demo_id or not self.advanced_writable:
            return self.demo.advanced_preview(mid, changes)
        return self.relay.advanced_preview(mid, changes)

    def correct_advanced(self, mid, version, changes, actor):
        if not self.advanced_writable or mid == self.demo_id:
            raise ApiError(403, "advanced_write_disabled")
        return self.relay.correct_advanced(mid, version, changes)
