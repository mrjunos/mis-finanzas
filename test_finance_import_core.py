"""Exercise the exact shared processor without initializing Google SDKs."""
import ast
import datetime
from pathlib import Path
import types
import unittest
from unittest.mock import Mock


def load_core():
    names = {"process_pending_message", "pending_ids", "drain_pending"}
    tree = ast.parse(Path("gmail_finanzas_sync.py").read_text())
    tree.body = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    ns = {
        "datetime": datetime,
        "BOGOTA": datetime.timezone(datetime.timedelta(hours=-5)),
        "MAX_BODY_CHARS": 3500,
        "firestore": types.SimpleNamespace(transactional=object(), SERVER_TIMESTAMP=object()),
        "looks_like_statement": Mock(return_value=False),
        "is_third_party_uber_rides_alert": Mock(return_value=False),
        "extract_email_body": Mock(return_value="Synthetic purchase 123"),
        "process_withdrawal": Mock(return_value=None),
        "registrar_transaccion": Mock(return_value=True),
        "procesar_texto_con_ia": Mock(return_value=({"type": "debit"}, [])),
        "is_processed": Mock(side_effect=[False, True]),
        "mark_as_processed": Mock(),
        "save_processed_email": Mock(),
    }
    exec(compile(tree, "gmail_finanzas_sync.py", "exec"), ns)
    return ns


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.core, self.db, self.api, self.client = load_core(), Mock(), Mock(), Mock()
        self.msgs = self.api.users.return_value.messages.return_value
        self.msgs.get.return_value.execute.return_value = {"labelIds": ["L"], "payload": {"headers": []}}
        self.run_one = self.core["process_pending_message"]

    def test_duplicate_signal_skips_second_parse_and_write(self):
        for expected in ("processed", "existing"):
            self.assertEqual(self.run_one(self.db, self.api, self.client, "L", "demo"), expected)
        self.core["procesar_texto_con_ia"].assert_called_once()
        self.core["registrar_transaccion"].assert_called_once()
        self.assertEqual(self.core["registrar_transaccion"].call_args.kwargs["email_id"], "demo")

    def test_failed_classification_keeps_pending_label(self):
        self.core["procesar_texto_con_ia"].return_value = (None, [])
        self.assertEqual(self.run_one(self.db, self.api, self.client, "L", "demo"), "retry")
        self.core["mark_as_processed"].assert_not_called()
        self.core["registrar_transaccion"].assert_not_called()

    def test_withdrawal_held_for_manual_resolution_is_not_run_through_ai(self):
        self.core["process_withdrawal"].return_value = {"removeLabel": False}
        self.assertEqual(self.run_one(self.db, self.api, self.client, "L", "demo"), "held")
        self.core["procesar_texto_con_ia"].assert_not_called()
        self.core["mark_as_processed"].assert_not_called()

    def test_snapshot_reads_bounded_pages_and_deduplicates(self):
        self.msgs.list.return_value.execute.side_effect = [
            {"messages": [{"id": "one"}], "nextPageToken": "next"},
            {"messages": [{"id": "one"}, {"id": "two"}], "nextPageToken": "later"},
        ]
        self.assertEqual(self.core["pending_ids"](self.api, "L", max_pages=2),
                         (["one", "two"], True))
        self.assertEqual(self.msgs.list.call_args.kwargs["pageToken"], "next")

    def test_removed_label_never_reaches_processor(self):
        self.msgs.get.return_value.execute.return_value = {"labelIds": []}
        self.assertEqual(self.run_one(self.db, self.api, self.client, "L", "demo"), "not_pending")
        self.core["registrar_transaccion"].assert_not_called()


if __name__ == "__main__":
    unittest.main()

class IgnoreMarkerTests(unittest.TestCase):
    def test_ignored_mail_creates_marker_without_updating_existing(self):
        import os
        from unittest.mock import patch
        from google.api_core.exceptions import AlreadyExists
        tree = ast.parse(Path("gmail_finanzas_sync.py").read_text())
        tree.body = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                     and node.name == "save_processed_email"]
        ns = {"os": os, "PROCESSED_COLLECTION": "processed_gmail_ids",
              "firestore": types.SimpleNamespace(SERVER_TIMESTAMP="server")}
        exec(compile(tree, "gmail_finanzas_sync.py", "exec"), ns)
        db = Mock()
        ref = db.collection.return_value.document.return_value
        ref.create.side_effect = [None, AlreadyExists("synthetic")]
        with patch.dict(os.environ, {"FINANCE_IMPORT_MODE": "write", "K_REVISION": "test-cutover"}):
            for _ in range(2):
                ns["save_processed_email"](db, "synthetic")
        ref.set.assert_not_called()
        self.assertEqual(ref.create.call_args.args[0]["importRevision"], "test-cutover")
