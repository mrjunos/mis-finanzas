import datetime as dt
import json
import unittest
from unittest.mock import Mock
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "public"))
from app import build_app
from summary import aggregate

TODAY = dt.date(2026,12,14)
PATH = "/widget/" + "a"*32

def row(**edits):
    return {"date":"2026-12-14", "context":"personal", "type":"debit", "currency":"COP",
            "category":"Comida","amount":1234,"name":"DO_NOT_LEAK","account":"DO_NOT_LEAK",
            "source":{"gmailMessageId":"DO_NOT_LEAK"}} | edits

def sample(**edits):
    data = row()
    data.update(edits)
    return data


class SummaryTests(unittest.TestCase):
    def test_recent_months_and_flags(self):
        items = [row(),sample(date="2026-11-30",amount="1.50"),sample(date="2026-10-01",amount="1.01"),
                 sample(date="2026-09-30"),sample(date="2026-12-15"),
                 sample(type="credit"),sample(type="transfer"),sample(isTransfer=True),
                 sample(context="business"),sample(currency="USD"),sample(currency=None),
                 sample(amount="NaN"),sample(amount=True),sample(amount=-10),sample(date="not a date")]
        got = aggregate(items,TODAY)
        self.assertEqual([m["month"] for m in got["months"]],["2026-12","2026-11","2026-10"])
        self.assertEqual([m["total"] for m in got["months"]],[1234,1.5,1.01])
        self.assertNotIn("DO_NOT_LEAK",json.dumps(got))

    def test_month_boundary_and_custom_labels(self):
        data = [sample(date=dt.datetime(2026,12,1,0,30,tzinfo=dt.timezone.utc),
                       category={"name":"Nombre privado"},amount="2.20")]
        self.assertEqual(aggregate(data,TODAY)["months"][1]["categories"],{"Otros":2.2})

    def test_no_carry_to_month_outside_window(self):
        self.assertEqual([m["month"] for m in aggregate([],dt.date(2027,1,1))["months"]],
                         ["2027-01","2026-12","2026-11"])


class EndpointTests(unittest.TestCase):
    def setUp(self):
        self.payload = aggregate([row()],TODAY)
        self.read = Mock(return_value=json.dumps(self.payload).encode())
        self.app = build_app(self.read, PATH)

    def req(self, path=PATH, method="GET", qs=""):
        statuses = []
        body = b"".join(self.app({"PATH_INFO":path,"REQUEST_METHOD":method,"QUERY_STRING":qs},
                                 lambda status, headers:statuses.append((int(status.split()[0]),dict(headers)))))
        return *statuses[0], body

    def test_only_read_on_exact_url(self):
        self.assertEqual(self.req("/")[0],404)
        self.assertEqual(self.req(qs="month=1900-01")[0],404)
        self.assertEqual(self.req(method="POST")[0],405)
        self.read.assert_not_called()

    def test_safe_response_and_headers_on_get(self):
        self.payload["account"]="DO_NOT_LEAK"
        self.payload["months"][0]["transactions"]=[{"name":"DO_NOT_LEAK"}]
        self.payload["months"][0]["categories"]["DO_NOT_LEAK"]=999
        self.read.return_value=json.dumps(self.payload).encode()
        status, headers, body=self.req()
        self.assertEqual(status,200)
        self.assertEqual(headers["X-Robots-Tag"],"noindex, nofollow")
        self.assertIn("no-store",headers["Cache-Control"])
        self.assertNotIn(b"DO_NOT_LEAK",body)
        self.assertEqual(json.loads(body)["months"][0]["total"],1234)
        self.assertEqual(self.req(method="HEAD")[2],b"")

    def test_bad_snapshot_returns_generic_error(self):
        self.read.side_effect=RuntimeError("DO_NOT_LEAK")
        self.assertEqual(self.req()[0],503)
        self.assertNotIn(b"DO_NOT_LEAK",self.req()[2])

class SnapshotRefreshTests(unittest.TestCase):
    def test_each_read_uses_the_latest_generation(self):
        from app import snapshot_reader
        bucket = Mock()
        first = Mock()
        first.download_as_bytes.side_effect = [b"first-version", FileNotFoundError("old generation")]
        second = Mock()
        second.download_as_bytes.return_value = b"new-version"
        bucket.blob.side_effect = [first, second]
        read = snapshot_reader(bucket)
        self.assertEqual(read(), b"first-version")
        self.assertEqual(read(), b"new-version")
        self.assertEqual(bucket.blob.call_count, 2)
        first.download_as_bytes.assert_called_once()
        second.download_as_bytes.assert_called_once()

if __name__ == "__main__":
    unittest.main()
