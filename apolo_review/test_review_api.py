import hashlib
import io
import json
import unittest
from wsgiref.util import setup_testing_defaults
from wsgiref.validate import validator

from review_api import ApiError, create_app, ensure_source, patch_for, projection


TRANSACTION = {"date": "2026-12-14", "amount": 12345, "currency": "COP", "title": "TEST SHOP",
               "category": "Compras", "subcategory": "", "status": "pending", "type": "debit",
               "card": "test-card", "comments": "private synthetic comment",
               "source": {"provider": "gmail", "gmailMessageId": "test-message-1"}}
LOOKUP = "/v1/transactions:lookup"
REVIEW = "/v1/transactions:review"


class FakeStore:
    def __init__(self):
        self.data = dict(TRANSACTION)
        self.version = 1
        self.audit = []

    def lookup(self, mid):
        ensure_source(self.data, mid)
        return {"transaction": projection(self.data), "version": str(self.version)}

    def review(self, mid, version, update, actor):
        ensure_source(self.data, mid)
        if version != str(self.version):
            raise ApiError(412, "version_mismatch")
        patch = patch_for(self.data, update,
                          {"Compras": ["Ropa"], "Hogar": ["Internet"]},
                          ["test-card"])
        if patch:
            self.audit.append((actor, {k: self.data.get(k) for k in patch}, patch))
            self.data.update(patch)
            self.version += 1
        return {"transaction": projection(self.data), "changed": bool(patch)}


class HttpTest(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()
        def auth(value):
            if value != "Bearer synthetic-only":
                raise ApiError(401, "authentication_required")
            return "synthetic-actor"
        self.auth = auth
        self.scope = hashlib.sha256(b"test-message-1").hexdigest()
        self.app = validator(create_app(self.store, auth, read_scope=self.scope, write_scope=self.scope))

    def send(self, path, data, *, method="POST", auth=True, content_type="application/json"):
        raw = json.dumps(data).encode() if not isinstance(data, bytes) else data
        env = {}
        setup_testing_defaults(env)
        env.update({"REQUEST_METHOD": method, "PATH_INFO": path, "CONTENT_TYPE": content_type,
                    "QUERY_STRING": "", "CONTENT_LENGTH": str(len(raw)), "wsgi.input": io.BytesIO(raw)})
        if auth:
            env["HTTP_AUTHORIZATION"] = "Bearer synthetic-only"
        status = []
        def start_response(code, headers, exc_info=None):
            status.append(int(code.split()[0]))
            self.assertEqual(dict(headers)["Cache-Control"], "private, no-store")
        body = self.app(env, start_response)
        try:
            payload = json.loads(b"".join(body))
        finally:
            body.close()
        return status[0], payload

    def review(self, version="1", **patch):
        return self.send(REVIEW, {"gmailMessageId": "test-message-1", "version": version, "review": patch})

    def test_lookup_returns_only_projection_and_version(self):
        status, body = self.send(LOOKUP, {"gmailMessageId": "test-message-1"})
        self.assertEqual(status, 200)
        self.assertEqual(body["version"], "1")
        self.assertNotIn("source", body["transaction"])
        self.assertNotIn("comments", body["transaction"])
        self.assertNotIn("card", body["transaction"])

    def test_defaults_to_read_only(self):
        self.app = validator(create_app(self.store, self.auth, read_scope=self.scope))
        self.assertEqual(self.send(LOOKUP, {"gmailMessageId": "test-message-1"})[0], 200)
        self.assertEqual(self.review(title="Test socks"), (403, {"error": "review_disabled"}))
        self.assertFalse(self.store.audit)

    def test_write_scope_cannot_exceed_read_scope(self):
        other = hashlib.sha256(b"another-message").hexdigest()
        with self.assertRaises(ValueError):
            create_app(self.store, self.auth, read_scope=self.scope, write_scope=other)
        with self.assertRaises(ValueError):
            create_app(self.store, self.auth, write_scope=self.scope)

    def test_edit_existing_fields_review_and_audit(self):
        status, body = self.review(title="Test socks", category="Compras", subcategory="Ropa", status="reviewed")
        self.assertEqual(status, 200)
        self.assertEqual(body["transaction"]["status"], "reviewed")
        self.assertEqual(self.store.data["amount"], 12345)
        self.assertEqual(len(self.store.audit), 1)
        self.assertEqual(self.store.audit[0][0], "synthetic-actor")

    def test_stale_version_rejected_and_noop_not_logged(self):
        self.assertEqual(self.review(title="Test socks")[0], 200)
        self.assertEqual(self.review(title="Other")[0], 412)
        self.assertEqual(self.review(version="2", title="Test socks")[1]["changed"], False)
        self.assertEqual(len(self.store.audit), 1)

    def test_read_missing_and_no_create(self):
        self.assertEqual(self.send(LOOKUP, {"gmailMessageId": "nonexistent"})[0], 404)
        self.assertEqual(self.send(REVIEW, {"gmailMessageId": "nonexistent", "version": "1",
                                            "review": {"status": "reviewed"}})[0], 404)
        self.assertFalse(self.store.audit)

    def test_reject_unsafe_change_and_invalid_category(self):
        self.assertEqual(self.review(amount="2")[0], 400)
        self.assertEqual(self.review(card="new")[0], 400)
        self.assertEqual(self.review(status="pending")[0], 400)
        self.assertEqual(self.review(title="first\nsecond")[0], 400)
        self.assertEqual(self.review(category="Does not exist")[0], 422)
        self.assertEqual(self.review(subcategory="Does not exist")[0], 422)
        self.assertFalse(self.store.audit)

    def test_changing_category_clears_old_subcategory(self):
        self.store.data.update(subcategory="Ropa")
        self.assertEqual(self.review(category="Hogar")[0], 200)
        self.assertEqual(self.store.data["subcategory"], "")

    def test_requires_auth_and_safe_method(self):
        self.assertEqual(self.send(LOOKUP, {"gmailMessageId": "test-message-1"}, auth=False)[0], 401)
        self.assertEqual(self.send(LOOKUP, {"gmailMessageId": "test-message-1"}, method="GET")[0], 405)
        self.assertEqual(self.send(REVIEW, {}, method="DELETE")[0], 405)

    def test_rejects_ambiguous_or_invalid_bodies(self):
        self.assertEqual(self.send(LOOKUP, b'{"gmailMessageId":"x","gmailMessageId":"y"}')[0], 400)
        self.assertEqual(self.send(LOOKUP, {"gmailMessageId": "../other"})[0], 400)
        self.assertEqual(self.send(LOOKUP, {"gmailMessageId": "test-message-1"}, content_type="text/plain")[0], 415)
        self.assertEqual(self.send(LOOKUP, b"a"*4100)[0], 413)

    def test_unresolved_account_and_transfer_require_manual_review(self):
        self.store.data["cardResolution"] = {"status": "unresolved"}
        self.assertEqual(self.review(status="reviewed")[0], 409)
        self.store.data["cardResolution"] = {"status": "resolved"}
        self.store.data["card"] = "unknown"
        self.assertEqual(self.review(status="reviewed")[0], 409)
        self.store.data.update(type="transfer", card="test-card")
        self.assertEqual(self.review(status="reviewed")[0], 409)
        self.assertFalse(self.store.audit)


if __name__ == "__main__":
    unittest.main()
