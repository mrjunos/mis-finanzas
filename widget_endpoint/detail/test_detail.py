import datetime as dt
import json
import unittest
from detail import build_snapshot
from detail_reader import build_app, clean
from events import needs_refresh
from summary import aggregate

TODAY = dt.date(2026, 12, 15)
MONTH = "2026-12"
TOKEN = "T" * 48
ROW = {"date": "2026-12-15T02:00:00Z", "amount": 281487.74, "context": "personal",
       "currency": "COP", "type": "debit", "category": "Transporte",
       "title": "Private person *1234", "card": "00712345", "comments": "personal"}
NAME = "projects/test/databases/(default)/documents/finance_transactions/demo"

class DetailTest(unittest.TestCase):
    def test_projection_and_parity(self):
        rows = [ROW, ROW | {"title": "Metro", "amount": 4000, "date": "2026-12-15"},
                ROW | {"context": "business"}, ROW | {"isTransfer": True}, ROW | {"currency": "USD"},
                ROW | {"type": "credit"}, ROW | {"date": "2026-12-16"},
                ROW | {"category": "Private label", "amount": 12}]
        response = build_snapshot(rows, TODAY)[MONTH]
        totals = aggregate(rows, TODAY)["months"][0]["categories"]
        self.assertEqual({c["name"]: c["total"] for c in response["categories"]}, totals)
        expenses = response["categories"][0]["expenses"]
        self.assertEqual(expenses, [
            {"date": "2026-12-15", "amount": 4000, "description": "Metro"},
            {"date": "2026-12-14", "amount": 281487.74, "description": "Gasto en Transporte"},
        ])
        self.assertNotIn("Private", json.dumps(response))
        self.assertNotIn("00712345", json.dumps(response))

    def test_refresh_only_when_safe_detail_changes(self):
        a, b = (NAME, ROW), (NAME, ROW | {"title": "Metro"})
        self.assertFalse(needs_refresh([a,b], "test", TODAY))
        self.assertTrue(needs_refresh([a,b], "test", TODAY, True))
        self.assertFalse(needs_refresh([a,(NAME, ROW | {"title":"Other private value"})], "test", TODAY, True))

    def test_defense_in_depth(self):
        value = build_snapshot([ROW], TODAY)[MONTH]
        value["categories"][0]["expenses"][0].update({"description": "Private name", "account": "1234"})
        value["categories"][0]["total"] = 999
        rendered = clean(value, MONTH, TODAY)
        self.assertNotIn("Private", json.dumps(rendered))
        self.assertNotIn("account", json.dumps(rendered))
        self.assertEqual(rendered["categories"][0]["total"], 281487.74)

    def test_url_key_month_window_and_read_only(self):
        reads = []
        def read():
            reads.append(True)
            return json.dumps(build_snapshot([ROW], TODAY)).encode()
        app = build_app(TOKEN, read, lambda: TODAY)
        def request(path=f"/widget/{TOKEN}/detalle", query=f"month={MONTH}", method="GET"):
            response = []
            payload = b"".join(app({"PATH_INFO":path,"QUERY_STRING":query,"REQUEST_METHOD":method},
                                   lambda status, headers: response.extend([status, dict(headers)])))
            return *response, payload
        for options in ({ "path": "/widget/"+"X"*48+"/detalle"},
                        {"query": "month=2026-09"}, {"query": "month=2026-12&extra=1"}):
            self.assertTrue(request(**options)[0].startswith("404"))
        self.assertTrue(request(method="POST")[0].startswith("405"))
        self.assertEqual(reads, [])
        status, headers, payload = request()
        self.assertTrue(status.startswith("200"))
        self.assertIn("no-store", headers["Cache-Control"])
        self.assertEqual(json.loads(payload)["month"], MONTH)
        self.assertEqual(request(method="HEAD")[2], b"")

if __name__ == "__main__":
    unittest.main()
