"""Check the adapter's requested transaction operations, using no external SDK."""
import copy
import unittest

from review_api import ApiError, FirestoreStore
from test_review_api import TRANSACTION


class Revision:
    def __init__(self, number):
        self.number = number

    def rfc3339(self):
        return f"2026-12-14T00:00:00.{self.number:09d}Z"


class Snapshot:
    def __init__(self, record, revision):
        self.record = record
        self.exists = record is not None
        self.update_time = Revision(revision)

    def to_dict(self):
        return copy.deepcopy(self.record)


class Reference:
    def __init__(self, db, collection, key):
        self.db, self.collection, self.id = db, collection, key

    def get(self, *, transaction=None):
        if transaction is not None:
            if transaction.writes:
                raise AssertionError("Read after writes in transaction")
            transaction.reads.append((self.collection, self.id))
        data = self.db.data.get((self.collection, self.id))
        return Snapshot(data, self.db.revision)


class Collection:
    def __init__(self, db, name):
        self.db, self.name = db, name

    def document(self, key=None):
        if key is None:
            key = "new-audit"
        return Reference(self.db, self.name, key)


class FakeTransaction:
    def __init__(self, db):
        self.db = db
        self.reads, self.writes = [], []

    def update(self, ref, patch):
        self.writes.append(("update", ref.collection, ref.id, patch))

    def create(self, ref, fields):
        self.writes.append(("create", ref.collection, ref.id, fields))

    def commit(self):
        self.db.data = copy.deepcopy(self.db.data)
        for kind, collection, key, data in self.writes:
            path = collection, key
            if kind == "update":
                self.db.data[path].update(data)
            elif kind == "create":
                if path in self.db.data:
                    raise AssertionError("Already exists")
                self.db.data[path] = data
        self.db.revision += 1


class FakeDb:
    def __init__(self):
        self.data = {
            ("finance_transactions", "gmail_test-message-1"): copy.deepcopy(TRANSACTION),
            ("finance_settings", "default"): {"categories": [{"name": "Compras", "subcategories": ["Ropa"]}],
                                              "accounts": ["test-card"]},
        }
        self.revision = 1
        self.last = None

    def collection(self, name):
        return Collection(self, name)

    def transaction(self):
        self.last = FakeTransaction(self)
        return self.last


def transactional(fn):
    def wrapped(transaction):
        result = fn(transaction)
        if transaction.writes:
            transaction.commit()
        return result
    return wrapped


class FirestoreAdapterTest(unittest.TestCase):
    def setUp(self):
        self.db = FakeDb()
        self.store = FirestoreStore(self.db, transactional, "test-server-timestamp")
        self.mid = "test-message-1"

    def test_existing_lookup_and_atomic_review(self):
        first = self.store.lookup(self.mid)
        self.assertEqual(first["version"], "2026-12-14T00:00:00.000000001Z")
        result = self.store.review(self.mid, first["version"],
                                   {"title": "Test socks", "subcategory": "Ropa", "status": "reviewed"},
                                   "test-reviewer")
        self.assertTrue(result["changed"])
        self.assertEqual(result["transaction"]["amount"], 12345)
        self.assertEqual(self.db.last.reads, [("finance_transactions", "gmail_test-message-1"),
                                             ("finance_settings", "default")])
        self.assertEqual([w[:2] for w in self.db.last.writes],
                         [("update", "finance_transactions"), ("create", "apolo_finance_review_audit")])
        audit = self.db.data["apolo_finance_review_audit", "new-audit"]
        self.assertEqual(audit["before"]["title"], "TEST SHOP")
        self.assertEqual(audit["after"]["title"], "Test socks")
        self.assertEqual(audit["actor"], "test-reviewer")
        self.assertEqual(self.store.lookup(self.mid)["transaction"]["status"], "reviewed")

    def test_stale_version_does_not_write(self):
        first = self.store.lookup(self.mid)
        self.db.revision += 1
        self.db.data["finance_transactions", "gmail_test-message-1"]["title"] = "Manual Edit"
        with self.assertRaises(ApiError) as err:
            self.store.review(self.mid, first["version"], {"title": "Stale review"}, "test-reviewer")
        self.assertEqual(err.exception.status, 412)
        self.assertEqual(self.db.last.writes, [])
        self.assertEqual(self.store.lookup(self.mid)["transaction"]["title"], "Manual Edit")

    def test_missing_record_or_mismatched_source_does_not_write(self):
        for mid in ("missing", self.mid):
            if mid == self.mid:
                self.db.data["finance_transactions", "gmail_test-message-1"]["source"]["gmailMessageId"] = "wrong"
            with self.assertRaises(ApiError) as err:
                self.store.review(mid, "irrelevant", {"title": "Never written"}, "test-reviewer")
            self.assertEqual(err.exception.status, 404)
            self.assertEqual(self.db.last.writes, [])


if __name__ == "__main__":
    unittest.main()
