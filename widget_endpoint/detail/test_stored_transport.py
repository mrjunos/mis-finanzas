import unittest
from detail import accepted_labels, display_label

class StoredTransportTests(unittest.TestCase):
    def test_copies_safe_labels_verbatim_without_reading_payment_method(self):
        for name in ("Uber", "Metro", "Uber · Oficina", "DiDi · Oficina", "Metro · Terapia",
                     "Transporte · Oficina", "Transporte · Terapia"):
            with self.subTest(name=name):
                row = {"displayName": name, "title": "Uber", "comments": "Transferencia"}
                self.assertEqual(display_label(row, "Transporte"), name)
                self.assertIn(name, accepted_labels("Transporte"))

    def test_rejects_unapproved_strings_and_preserves_unmigrated_expenses(self):
        for name in ("Uber · 3110000000", "Metro · nombre@example.net", "", {"name": "Uber"}):
            self.assertEqual(display_label({"displayName": name}, "Transporte"), "Por identificar")
        self.assertEqual(display_label({"title": "UBER RIDES"}, "Transporte"), "Uber")
        self.assertEqual(display_label({"displayName": "Cine Colombia", "title": "Old source"}, "Estilo de Vida y Ocio"), "Cine Colombia")
        self.assertIn("Cine Colombia", accepted_labels("Estilo de Vida y Ocio"))
