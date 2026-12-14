"""Forward only one already-verified lookup, using a keyless service identity."""
import hashlib
import hmac
import json
import math
import re
import time
from urllib.parse import urlsplit

from review_api import ApiError, ID_RE


class PrivateReadRelay:
    def __init__(self, *, endpoint, audience, scope, until, post, mint, clock=time.time):
        target = urlsplit(endpoint)
        if (target.scheme != "https" or not target.netloc.endswith(".run.app")
                or target.path != "/mcp" or target.port is not None or target.username
                or target.query or target.fragment):
            raise ValueError("Expected an exact private Cloud Run MCP endpoint")
        if not re.fullmatch(r"[a-f0-9]{64}", scope) or not audience:
            raise ValueError("An exact lookup scope and identity audience are required")
        self.endpoint, self.audience, self.scope = endpoint, audience, scope
        self.until, self.post, self.mint, self.clock = until, post, mint, clock

    def lookup(self, mid):
        if (not isinstance(mid, str) or not ID_RE.fullmatch(mid)
                or not hmac.compare_digest(self.scope, hashlib.sha256(mid.encode()).hexdigest())):
            raise ApiError(404, "transaction_not_found")
        if self.clock() >= self.until:
            raise ApiError(403, "real_read_pilot_expired")
        try:
            token = self.mint(self.audience)
            response = self.post(
                self.endpoint, allow_redirects=False, timeout=(4, 9),
                headers={"Authorization": "Bearer " + token, "Accept": "application/json, text/event-stream",
                         "MCP-Protocol-Version": "2025-11-25"},
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                      "params": {"name": "lookup_transaction", "arguments": {"gmail_message_id": mid}}},
            )
            if response.status_code != 200:
                raise ValueError("Upstream lookup failed")
            result = response.json()["result"]
            if result.get("isError"):
                raise ValueError("Upstream rejected the lookup")
            data = result.get("structuredContent")
            if data is None:
                # Older private MCP deployments serialize dict output as one text block.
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
            row = data["transaction"]
            fields = {"title", "date", "amount", "currency", "status"}
            if (not isinstance(row, dict) or not {"amount", "currency", "title"} <= row.keys()
                    or type(row["amount"]) not in (int, float) or not math.isfinite(row["amount"])
                    or not all(isinstance(row[k], str) for k in fields & row.keys() if k != "amount")):
                raise ValueError("Invalid transaction projection")
        except Exception:
            # No tokens, identifiers, upstream bodies, or transaction details in logs.
            raise ApiError(503, "real_read_temporarily_unavailable") from None
        return {"synthetic": False, "read_only": True,
                "transaction": {key: row[key] for key in sorted(fields & row.keys())}}


class PilotConnector:
    writable = False
    grants = None

    def __init__(self, demo, demo_id, relay=None):
        self.demo, self.demo_id, self.relay = demo, demo_id, relay

    def lookup(self, mid):
        if mid == self.demo_id or self.relay is None:
            return self.demo.lookup(mid)
        return self.relay.lookup(mid)

    def advanced_preview(self, mid, changes):
        return self.demo.advanced_preview(mid, changes)
