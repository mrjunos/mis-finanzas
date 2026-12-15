import datetime as dt
import json
import unittest
from detail import accepted_labels, build_snapshot, display_label, fallback, source_missing
from detail_reader import clean
from events import needs_refresh
from summary import CATEGORIES, aggregate

TODAY = dt.date(2026, 12, 15)
ROW = {"date":"2026-12-15","currency":"COP","context":"personal","type":"debit","amount":12120,
       "category":"Transporte"}
DOC = "projects/test/databases/(default)/documents/finance_transactions/example"

class Descriptions(unittest.TestCase):
    def test_known_sources_and_decorations(self):
        for field, raw, label in (
            ("title","DLO UBER*RIDES","Uber"), ("title","UBER RIDES","Uber"),
            ("title","Éxito ref. 123456789012","Éxito"),
            ("merchant","Netflix.com","Netflix"), ("concept","Almuerzo","Almuerzo"),
            ("comments","Comercio: Metro Medellín","Metro"),
        ):
            with self.subTest(field=field, raw=raw):
                self.assertEqual(display_label({field:raw},"Transporte"),label)

    def test_transfer_has_only_confirmed_motive(self):
        name = "Transferencia QR a PERSONA SECRETA 3012345678"
        self.assertEqual(display_label({"title":name},"Comida"),"Transferencia")
        self.assertEqual(display_label({"title":name,"concept":"Almuerzo"},"Comida"),"Transferencia · Almuerzo")
        self.assertEqual(display_label({"title":"Transporte a terapia","comments":"Transferiste a 5555555555"},"Transporte"),"Transferencia · Transporte")

    def test_private_fields_never_render(self):
        marker = "PERSONA SECRETA"
        row = ROW | {"title":marker,"comments":"user@example.test", "subcategory": marker,
                     "accountNumber":"123456789", "document":"456789123"}
        raw = build_snapshot([row],TODAY)["2026-12"]
        raw["categories"][0]["expenses"][0]["description"] = marker
        payload = json.dumps(clean(raw,"2026-12",TODAY))
        for forbidden in (marker,"user@","123456789","456789123","accountNumber"):
            self.assertNotIn(forbidden,payload)

    def test_missing_distinct_from_safe_category_fallback(self):
        self.assertTrue(source_missing({"title":"Sin concepto especificado","comments":"Importado automáticamente desde Gmail vía IA"}))
        self.assertEqual(display_label({},"Comida"),"Por identificar")
        self.assertEqual(display_label({"title":"A new shop"},"Comida"),fallback("Comida"))
        self.assertEqual(display_label({"subcategory":"Metro / Bus"},"Transporte"),"Transporte público")

    def test_safe_labels_short_and_older_reader_data_supported(self):
        self.assertIn("Viaje en app",accepted_labels("Transporte"))
        for cat in CATEGORIES:
            self.assertTrue(all(len(label)<=40 for label in accepted_labels(cat)))

    def test_detail_refreshes_when_subcategory_or_note_gets_useful(self):
        self.assertTrue(needs_refresh([(DOC,ROW),(DOC,ROW | {"subcategory":"Metro / Bus"})],"test",TODAY,True))
        self.assertTrue(needs_refresh([(DOC,ROW),(DOC,ROW | {"comments":"Comercio: Metro"})],"test",TODAY,True))
        self.assertFalse(needs_refresh([(DOC,ROW),(DOC,ROW | {"comments":"Comercio: Metro"})],"test",TODAY,False))

    def test_totals_unchanged(self):
        rows = [ROW | {"title":"UBER RIDES"}, ROW | {"title":"Unknown","amount":2000}]
        detail = build_snapshot(rows,TODAY)["2026-12"]
        self.assertEqual({c["name"]:c["total"] for c in detail["categories"]},
                         aggregate(rows,TODAY)["months"][0]["categories"])

if __name__ == "__main__":
    unittest.main()
