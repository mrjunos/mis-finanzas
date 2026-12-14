import base64
import io
import json
import unittest
from unittest.mock import Mock

from finance_ingest_wsgi import make_app, scoped_import

MAILBOX = 'owner@example.test'
SUB = 'projects/demo-finance/subscriptions/gmail'
PENDING = {"counts": {"pending": 1}, "has_more": False}


def notice(*, mailbox=MAILBOX, history_id="1234", subscription=SUB):
    data = base64.urlsafe_b64encode(json.dumps({"emailAddress": mailbox, "historyId": history_id}).encode()).decode().rstrip("=")
    return {"subscription": subscription, "message": {"data": data}}


def request(app, path="/push", payload=None, method="POST"):
    data = json.dumps(payload).encode() if payload is not None else b""
    capture = []
    response = app({"PATH_INFO": path, "REQUEST_METHOD": method,
                    "CONTENT_LENGTH": str(len(data)), "wsgi.input": io.BytesIO(data)},
                   lambda status, headers: capture.append((status, headers)))
    return int(capture[0][0].split()[0]), b"".join(response)


class PushTests(unittest.TestCase):
    def setup_app(self, mode="shadow"):
        process, renew = Mock(return_value=PENDING), Mock(return_value={"expiration": "9999"})
        return make_app(process, renew, mailbox=MAILBOX, subscription=SUB, mode=mode), process, renew

    def test_shadow_valid_notice_never_asks_worker_to_write(self):
        app, process, renew = self.setup_app()
        self.assertEqual(request(app, payload=notice()), (204, b""))
        process.assert_called_once_with(shadow=True)
        renew.assert_not_called()

    def test_rejects_malformed_foreign_and_unknown_cursor(self):
        app, process, _ = self.setup_app()
        for event in ([], {}, notice(mailbox="other@example.test"), notice(history_id="NaN"),
                      notice(subscription="projects/demo-finance/subscriptions/other"),
                      {"subscription": SUB, "message": {"data": "??"}}):
            self.assertEqual(request(app, payload=event)[0], 400)
        process.assert_not_called()

    def test_write_ack_and_transient_retry(self):
        app, process, _ = self.setup_app("write")
        process.side_effect = [
            {"counts": {"processed": 1}, "has_more": False},
            {"counts": {"retry": 1}, "has_more": False},
            {"counts": {}, "has_more": True},
            RuntimeError("MUST NOT APPEAR"),
            {"counts": {"held": 1}, "has_more": False},
        ]
        for expected in (204, 503, 503, 503, 204):
            self.assertEqual(request(app, payload=notice()), (expected, b""))
        self.assertTrue(all(call.kwargs == {"shadow": False} for call in process.call_args_list))

    def test_explicit_repair_and_renew_routes_do_not_call_each_other(self):
        app, process, renew = self.setup_app()
        self.assertEqual(request(app, "/healthz", method="GET")[0], 204)
        self.assertEqual(request(app, "/renew-watch", method="GET")[0], 405)
        self.assertEqual(request(app, "/renew-watch")[0], 204)
        renew.assert_called_once_with()
        process.assert_not_called()
        self.assertEqual(request(app, "/reconcile")[0], 204)
        process.assert_called_once_with(shadow=True)

    def test_single_write_calls_scoped_processor_and_retries_transient_error(self):
        app, run, renew = self.setup_app("single-write")
        run.side_effect = [{"counts": {"retry": 1}, "has_more": False},
                           {"counts": {"existing": 1}, "has_more": False}]
        self.assertEqual(request(app, payload=notice())[0], 503)
        self.assertEqual(request(app, payload=notice())[0], 204)
        self.assertTrue(all(call.kwargs == {"shadow": False} for call in run.call_args_list))
        renew.assert_not_called()

    def test_scoped_candidate_and_replay(self):
        db, gmail, classifier, factory = Mock(), Mock(), Mock(), Mock()
        factory.return_value = classifier
        process = Mock(return_value="processed")
        already_processed = Mock(side_effect=[False, True])
        args = ("0123456789abcdef", process, already_processed, db, gmail, factory, "L")
        self.assertEqual(scoped_import(*args)["counts"], {"processed": 1})
        self.assertEqual(scoped_import(*args)["counts"], {"existing": 1})
        process.assert_called_once_with(db, gmail, classifier, "L", "0123456789abcdef")
        factory.assert_called_once_with()

    def test_invalid_candidate_never_invokes_mail_or_classifier(self):
        process, probe, factory = Mock(), Mock(), Mock()
        with self.assertRaises(ValueError):
            scoped_import("*", process, probe, Mock(), Mock(), factory, "L")
        process.assert_not_called()
        probe.assert_not_called()
        factory.assert_not_called()

    def test_invalid_mode_fails_before_traffic(self):
        with self.assertRaises(ValueError):
            self.setup_app("on")

    def test_oversized_payload_never_runs_import(self):
        app, process, _ = self.setup_app()
        self.assertEqual(request(app, payload="x" * 20000)[0], 413)
        process.assert_not_called()


if __name__ == "__main__":
    unittest.main()
