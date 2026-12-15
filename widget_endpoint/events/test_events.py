import datetime as dt
import io
import unittest
from unittest.mock import Mock

from events import EVENT_TYPE, build_app, decode_docs, needs_refresh

TODAY = dt.date(2026, 12, 14)
DOC = "projects/demo/databases/(default)/documents/finance_transactions/fixture"


def data(**updates):
    return {"context":"personal","type":"debit","currency":"COP","date":"2026-12-14",
            "category":{"name":"Comida"},"amount":10000} | updates


class FilterTests(unittest.TestCase):
    def test_creation_correction_deletion(self):
        self.assertTrue(needs_refresh([("",{}),(DOC,data())],"demo",TODAY))
        self.assertTrue(needs_refresh([(DOC,data()),(DOC,data(category="Transporte"))],"demo",TODAY))
        self.assertTrue(needs_refresh([(DOC,data()),("",{})],"demo",TODAY))

    def test_irrelevant_changes_do_not_query(self):
        self.assertFalse(needs_refresh([(DOC,data()),(DOC,data(title="Synthetic title"))],"demo",TODAY))
        for irrelevant in (data(context="business"),data(type="credit"),data(isTransfer=True),
                           data(currency="USD"),data(date="2020-02-01")):
            self.assertFalse(needs_refresh([("",{}),(DOC,irrelevant)],"demo",TODAY))
        self.assertFalse(needs_refresh([("",{}),(DOC+"/private/subdoc",data())],"demo",TODAY))

    def test_official_protobuf_round_trip(self):
        from google.events.cloud import firestore as event_firestore
        e = event_firestore.DocumentEventData(value={"name":DOC,"fields":{
            "context":{"string_value":"personal"},"type":{"string_value":"debit"},
            "currency":{"string_value":"COP"},"date":{"string_value":"2026-12-14"},
            "amount":{"integer_value":10000},
            "category":{"map_value":{"fields":{"name":{"string_value":"Comida"}}}},
            "title":{"string_value":"Fixture lunch"},
            "accountNumber":{"string_value":"Exclude me"},
        }})
        docs = decode_docs(e._pb.SerializeToString())
        self.assertTrue(needs_refresh(docs,"demo",TODAY))
        self.assertEqual(docs[1][1]["category"],"Comida")
        self.assertEqual(docs[1][1]["title"],"Fixture lunch")
        self.assertNotIn("accountNumber",docs[1][1])


class HandlerTests(unittest.TestCase):
    def test_only_relevant_changes_trigger_private_writer(self):
        active = [[("",{}),(DOC,data(context="business"))],
                  [("",{}),(DOC,data())]]
        refresh = Mock(return_value="unchanged")
        app = build_app("demo",refresh,decoder=Mock(side_effect=active),clock=lambda:TODAY)
        statuses=[]
        req={"PATH_INFO":"/firestore","REQUEST_METHOD":"POST","CONTENT_TYPE":"application/protobuf",
             "HTTP_CE_TYPE":EVENT_TYPE,"CONTENT_LENGTH":"1"}
        for _ in range(2):
            app(req|{"wsgi.input":io.BytesIO(b"x")},lambda s,h:statuses.append(s))
        self.assertEqual(statuses,["204 No Content","204 No Content"])
        refresh.assert_called_once_with(TODAY)

    def test_reconciliation_still_reports_write_errors(self):
        refresh = Mock(side_effect=ValueError("private"))
        app=build_app("demo",refresh,clock=lambda:TODAY)
        status=[]
        response=app({"PATH_INFO":"/reconcile","REQUEST_METHOD":"POST"},lambda s,h:status.append(s))
        self.assertEqual(status,["503 Service Unavailable"])
        self.assertEqual(response,[b""])


if __name__ == "__main__":
    unittest.main()

