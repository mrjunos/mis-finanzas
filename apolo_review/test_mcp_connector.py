import base64
import hashlib
import json
import unittest

from advanced import APPROVAL_CONTEXT, OwnerGrants, ed25519_verifier
from connector_core import FinanceConnector
from mcp_server import build_app
from review_api import ApiError, FirestoreStore
from test_firestore_store import FakeDb, transactional

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    from starlette.testclient import TestClient
except ImportError:
    Ed25519PrivateKey = None


MID, CALLER, NOW = "test-message-1", "synthetic-connector", 1000
HASH = hashlib.sha256(MID.encode()).hexdigest()
AUD = "mis-finanzas-mcp-pilot-test"


def auth(value):
    if value != "Bearer synthetic":
        raise ApiError(401, "authentication_required")
    return CALLER


@unittest.skipUnless(Ed25519PrivateKey is not None, "Install requirements-mcp.txt for connector tests")
class ConnectorTest(unittest.TestCase):
    def setUp(self):
        self.db = FakeDb()
        self.store = FirestoreStore(self.db, transactional, "server-time")
        self.key = Ed25519PrivateKey.generate()
        pem = self.key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
        self.grants = OwnerGrants(ed25519_verifier(pem), audience=AUD, clock=lambda: NOW)
        self.connector = FinanceConnector(self.store, read_scope=HASH, write_scope=HASH, grants=self.grants)
        self.patch = {"amount": 13345, "date": "2026-12-13"}
        self.version = self.connector.lookup(MID)["version"]

    def grant(self, **overrides):
        claims = {"aud": AUD, "actor": CALLER, "mid": MID, "version": self.version,
                  "operation": "correct_existing_ledger_record", "changes": self.patch,
                  "iat": NOW-1, "exp": NOW+300, "jti": "approval-01", **overrides}
        payload = json.dumps(claims, sort_keys=True).encode()
        signature = self.key.sign(APPROVAL_CONTEXT + payload)
        return ".".join(base64.urlsafe_b64encode(v).decode().rstrip("=") for v in (payload, signature))

    def assert_error(self, code, fn, *args):
        with self.assertRaises(ApiError) as caught:
            fn(*args)
        self.assertEqual(caught.exception.code, code)

    def test_preview_is_read_only_and_advanced_apply_is_atomic(self):
        plan = self.connector.advanced_preview(MID, self.patch)
        self.assertEqual(plan["before"]["amount"], 12345)
        self.assertEqual(plan["after"], self.patch)
        self.assertIsNone(self.db.last)
        self.assertTrue(self.connector.advanced_apply(MID, plan["version"], self.patch, self.grant(), CALLER)["changed"])
        actual = self.connector.lookup(MID)["transaction"]
        self.assertEqual(actual["amount"], 13345)
        self.assertEqual(actual["title"], "TEST SHOP")
        self.assertEqual(self.db.last.writes[0][0], "update")
        self.assertEqual(self.db.last.writes[1][:3], ("create", "apolo_finance_review_audit", "advanced_approval-01"))
        self.assert_error("version_mismatch", self.connector.advanced_apply, MID, plan["version"],
                          self.patch, self.grant(), CALLER)

    def test_tamper_expiry_identity_and_unsupported_change(self):
        self.assert_error("owner_approval_invalid", self.connector.advanced_apply, MID, self.version,
                          {"amount": 1}, self.grant(), CALLER)
        self.assert_error("owner_approval_invalid", self.connector.advanced_apply, MID, self.version,
                          self.patch, self.grant(exp=NOW), CALLER)
        self.assert_error("owner_approval_invalid", self.connector.advanced_apply, MID, self.version,
                          self.patch, self.grant(), "wrong-caller")
        self.assert_error("owner_approval_invalid", self.connector.advanced_apply, MID, self.version,
                          self.patch, self.grant(aud="another-resource"), CALLER)
        self.assert_error("unsupported_advanced_fields", self.connector.advanced_preview, MID, {"card": "other"})
        self.assert_error("invalid_cop_amount", self.connector.advanced_preview, MID, {"amount": True})
        self.assert_error("invalid_transaction_date", self.connector.advanced_preview, MID, {"date": "2026-02-30"})
        self.assert_error("transaction_not_found", self.connector.lookup, "unrelated")
        self.assertIsNone(self.db.last)

    def test_ordinary_route_cannot_edit_advanced_fields(self):
        self.assert_error("invalid_review_fields", self.connector.review, MID, self.version, {"amount": "1"}, CALLER)
        readonly = FinanceConnector(self.store, read_scope=HASH)
        self.assert_error("advanced_write_disabled", readonly.advanced_apply,
                          MID, self.version, self.patch, self.grant(), CALLER)
        self.assert_error("review_disabled", readonly.review, MID, self.version, {"title": "Test"}, CALLER)

    def test_authenticated_mcp_http_discovery_and_apply(self):
        headers = {"Authorization": "Bearer synthetic", "Accept": "application/json, text/event-stream",
                   "MCP-Protocol-Version": "2025-11-25"}
        with TestClient(build_app(self.connector, auth, allowed_hosts=["testserver"])) as client:
            def rpc(method, params=None, override=None):
                return client.post("/mcp", headers=headers if override is None else override,
                                   json={"id": 1, "jsonrpc": "2.0", "method": method, "params": params or {}})

            self.assertEqual(rpc("tools/list", override={}).status_code, 401)
            self.assertEqual(rpc("tools/list", override={**headers, "Origin": "https://untrusted.example"}).status_code, 403)
            self.assertEqual(rpc("tools/list", override={**headers, "Host": "unknown.example"}).status_code, 421)
            handshake = rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                           "clientInfo": {"name": "synthetic", "version": "1"}})
            self.assertEqual(handshake.status_code, 200)
            listing = rpc("tools/list")
            self.assertIn("private, no-store", listing.headers["Cache-Control"])
            names = {entry["name"] for entry in listing.json()["result"]["tools"]}
            self.assertEqual(names, {"lookup_transaction", "correct_review",
                                     "preview_advanced_correction", "apply_advanced_correction"})
            args = {"name": "apply_advanced_correction",
                    "arguments": {"gmail_message_id": MID, "version": self.version,
                                  "changes": self.patch, "owner_approval": self.grant()}}
            response = rpc("tools/call", args).json()
            self.assertFalse(response["result"].get("isError"))
            self.assertEqual(self.connector.lookup(MID)["transaction"]["amount"], 13345)

    def test_mcp_read_only_does_not_expose_write_tools(self):
        readonly = FinanceConnector(self.store, read_scope=HASH)
        with TestClient(build_app(readonly, auth, allowed_hosts=["testserver"])) as client:
            result = client.post("/mcp", headers={"Authorization": "Bearer synthetic",
                                 "Accept": "application/json, text/event-stream"},
                                 json={"id": 1, "jsonrpc": "2.0", "method": "tools/list"})
        self.assertEqual({x["name"] for x in result.json()["result"]["tools"]},
                         {"lookup_transaction", "preview_advanced_correction"})

    def test_anonymous_discovery_does_not_allow_calls(self):
        readonly = FinanceConnector(self.store, read_scope=HASH)
        with TestClient(build_app(readonly, auth, allowed_hosts=["testserver"],
                                  discovery_only_without_token=True)) as client:
            headers = {"Accept": "application/json, text/event-stream"}
            listing = client.post("/mcp", headers=headers,
                                  json={"id": 1, "jsonrpc": "2.0", "method": "tools/list"})
            self.assertEqual(listing.status_code, 200)
            names = {item["name"]: item for item in listing.json()["result"]["tools"]}
            self.assertEqual(names["lookup_transaction"]["_meta"]["securitySchemes"],
                             [{"type": "oauth2", "scopes": ["openid"]}])
            args = {"name": "lookup_transaction", "arguments": {"gmail_message_id": MID}}
            method = {"id": 2, "jsonrpc": "2.0", "method": "tools/call", "params": args}
            self.assertEqual(client.post("/mcp", headers=headers, json=method).status_code, 401)
            authorized = client.post("/mcp", headers={**headers, "Authorization": "Bearer synthetic"},
                                     json=method)
            self.assertEqual(authorized.status_code, 200)
            self.assertIn("TEST SHOP", authorized.text)
            self.assertIsNone(self.db.last)

    def test_imported_scope_does_not_grant_unbounded_advanced_access(self):
        store = self.store
        base = store.lookup(MID)["transaction"]
        for k, mid in enumerate(("0123456789abcdef", "1234567890abcdef")):
            row = {**base, "source": {"provider": "gmail", "gmailMessageId": mid}, "card": "test-card"}
            self.db.data[("finance_transactions", "gmail_" + mid)] = row
        with self.assertRaises(ValueError):
            FinanceConnector(store, imported_reads=True, imported_writes=True, grants=self.grants)
        mode = FinanceConnector(store, imported_reads=True, imported_writes=True)
        first = mode.lookup("0123456789abcdef")
        self.assertEqual(mode.lookup("1234567890abcdef")["transaction"]["amount"], 12345)
        self.assert_error("transaction_not_found", mode.lookup, MID)
        self.assert_error("invalid_review_fields", mode.review, "0123456789abcdef",
                          first["version"], {"date": "2026-12-13"}, CALLER)
        self.assert_error("advanced_write_disabled", mode.advanced_apply, "0123456789abcdef",
                          first["version"], {"amount": 1}, self.grant(), CALLER)
        self.assertTrue(mode.review("0123456789abcdef", first["version"], {"title": "Updated"}, CALLER)["changed"])
        self.assertEqual(mode.lookup("0123456789abcdef")["transaction"]["amount"], 12345)
        self.assertEqual(mode.lookup("1234567890abcdef")["transaction"]["title"], base["title"])

    def test_separate_advanced_toggle_preserves_audit_and_leaves_unrelated_fields(self):
        mid = "0123456789abcdef"
        row = {"amount": 12345, "date": "2026-12-14", "currency": "COP", "title": "Original",
               "type": "debit", "source": {"provider": "gmail", "gmailMessageId": mid}, "card": "test-card"}
        self.db.data[("finance_transactions", "gmail_" + mid)] = row
        inactive = FinanceConnector(self.store, imported_reads=True, imported_writes=True)
        self.assert_error("advanced_write_disabled", inactive.correct_advanced, mid,
                          self.version, {"amount": 5000}, CALLER)
        active = FinanceConnector(self.store, imported_reads=True, imported_writes=True, imported_advanced=True)
        version = active.lookup(mid)["version"]
        self.assert_error("unsupported_advanced_fields", active.correct_advanced, mid, version,
                          {"card": "distant-account"}, CALLER)
        result = active.correct_advanced(mid, version, {"amount": 13000}, CALLER)
        self.assertEqual(result, {"changed": True, "fields": ["amount"]})
        self.assertEqual(active.lookup(mid)["transaction"]["title"], "Original")
        audit = self.db.last.writes[1][3]
        self.assertEqual(audit["before"], {"amount": 12345})
        self.assertEqual(audit["after"], {"amount": 13000})
        self.assert_error("version_mismatch", active.correct_advanced, mid, version, {"amount": 13000}, CALLER)
