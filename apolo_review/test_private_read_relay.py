import hashlib
import json
import unittest
from unittest.mock import Mock

from private_read_relay import PilotConnector, PrivateReadRelay
from review_api import ApiError


class PrivateRelayTest(unittest.TestCase):
    def setUp(self):
        self.mid = "synthetic-allowlist"
        self.row = {"title": "Test", "date": "2026-12-14", "status": "reviewed", "currency": "COP",
                    "amount": 12345, "card": "ignored"}
        self.response = Mock(status_code=200)
        self.response.json.return_value = {"result": {"structuredContent": {"transaction": self.row, "version": "opaque-version"}}}
        self.post = Mock(return_value=self.response)
        self.mint = Mock(return_value="fixture-token")
        self.relay = PrivateReadRelay(endpoint="https://private-example.run.app/mcp", audience="example",
                                      scope=hashlib.sha256(self.mid.encode()).hexdigest(), until=40,
                                      post=self.post, mint=self.mint, clock=lambda: 20)

    def test_one_read_with_projected_response_and_no_redirects(self):
        result = self.relay.lookup(self.mid)
        self.assertFalse(result["synthetic"])
        self.assertTrue(result["read_only"])
        self.assertEqual(result["transaction"]["amount"], 12345)
        self.assertNotIn("card", result["transaction"])
        self.mint.assert_called_once_with("example")
        self.assertFalse(self.post.call_args.kwargs["allow_redirects"])
        self.assertEqual(self.post.call_args.kwargs["json"]["params"]["name"], "lookup_transaction")

    def test_wrong_record_expired_scope_and_no_writes(self):
        for mid, end in [("another-id", 40), (self.mid, 20)]:
            self.relay.until = end
            with self.assertRaises(ApiError):
                self.relay.lookup(mid)
        self.mint.assert_not_called()
        self.post.assert_not_called()
        self.assertFalse(PilotConnector(Mock(), "demo", self.relay).writable)

    def test_remote_errors_are_not_forwarded(self):
        self.response.status_code = 403
        with self.assertRaises(ApiError) as error:
            self.relay.lookup(self.mid)
        self.assertEqual(error.exception.code, "ledger_call_temporarily_unavailable")

    def test_demo_and_preview_never_forward_to_private_relay(self):
        demo = Mock()
        router = PilotConnector(demo, "demo", self.relay)
        router.lookup("demo")
        router.advanced_preview(self.mid, {"amount": 13000})
        demo.lookup.assert_called_once_with("demo")
        demo.advanced_preview.assert_called_once()
        self.post.assert_not_called()


    def test_legacy_text_result_is_read_without_exposing_unprojected_fields(self):
        raw = json.dumps({"transaction": self.row, "version": "opaque-version"})
        self.response.json.return_value = {"result": {"content": [{"type": "text", "text": raw}],
                                                      "isError": False}}
        self.assertEqual(self.relay.lookup(self.mid)["transaction"]["amount"], 12345)
        self.assertNotIn("card", self.relay.lookup(self.mid)["transaction"])

    def test_imported_review_has_fixed_tool_and_rejects_amount_or_unchecked(self):
        relay = PrivateReadRelay(endpoint="https://private-example.run.app/mcp", audience="example",
                                 post=self.post, mint=self.mint, imported=True, allow_review=True)
        with self.assertRaises(ApiError):
            relay.review("0123456789abcdef", "v1", {"amount": "99"})
        with self.assertRaises(ApiError):
            relay.review("0123456789abcdef", "v1", {"status": "pending"})
        with self.assertRaises(ApiError):
            relay.review("not-a-gmail-id", "v1", {"title": "Updated"})
        self.post.assert_not_called()
        self.response.json.return_value = {"result": {"structuredContent":
                                         {"transaction": self.row, "changed": True}}}
        out = relay.review("0123456789abcdef", "v1", {"title": "Updated"})
        args = self.post.call_args.kwargs["json"]["params"]
        self.assertEqual(args["name"], "correct_review")
        self.assertEqual(args["arguments"]["version"], "v1")
        self.assertTrue(out["changed"])

    def test_forwards_known_version_conflict_without_leaking_detail(self):
        relay = PrivateReadRelay(endpoint="https://private-example.run.app/mcp", audience="example",
                                 post=self.post, mint=self.mint, imported=True, allow_review=True)
        self.response.json.return_value = {"result": {"structuredContent":
                                         {"ok": False, "status": 412, "code": "version_mismatch", "private": "hidden"}}}
        with self.assertRaises(ApiError) as error:
            relay.review("0123456789abcdef", "v1", {"title": "Updated"})
        self.assertEqual(error.exception.status, 412)
        self.assertEqual(error.exception.code, "version_mismatch")
