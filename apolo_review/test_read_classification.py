import unittest

from private_read_relay import PrivateReadRelay
from review_api import ApiError, parse_update, projection


class ClassificationReadTest(unittest.TestCase):
    def test_both_layers_return_only_requested_read_fields(self):
        row = {"title":"Synthetic shop","currency":"COP","amount":777,
               "context":"business","type":"debit","card":"Bancolombia 1234-5678-9012","destinationCard":"omit",
               "source": {"gmailMessageId":"omit"},"comments":"omit"}
        projected = projection(row)
        expected = {"title":"Synthetic shop","currency":"COP","amount":777,
                    "context":"business","type":"debit","originAccount":"Bancolombia ••••9012"}
        self.assertEqual(projected,expected)
        self.assertEqual(PrivateReadRelay._projection({"transaction":projected}),expected)
        self.assertNotIn("card", projected)

    def test_accounts_follow_direction(self):
        self.assertEqual(projection({"type":"credit","card":"Nequi BK"}),
                         {"type":"credit","destinationAccount":"Nequi BK"})
        self.assertEqual(projection({"type":"transfer","card":"Ahorros","destinationCard":"Nequi BK"}),
                         {"type":"transfer","originAccount":"Ahorros","destinationAccount":"Nequi BK"})
        self.assertEqual(projection({"type":"debit","card":"general"}),
                         {"type":"debit"})

    def test_legacy_transfer_is_normalized(self):
        self.assertEqual(projection({"type":"debit","isTransfer":True,"context":"personal"}),
                         {"type":"transfer","context":"personal"})

    def test_unknown_values_are_not_invented_or_forwarded(self):
        row = {"title":"Synthetic","currency":"COP","amount":1,"type":"raw private label",
               "context":{"account":"omit"}}
        for val in (projection(row),PrivateReadRelay._projection({"transaction":row})):
            self.assertNotIn("type",val)
            self.assertNotIn("context",val)

    def test_read_fields_are_not_editable(self):
        for change in ({"type":"transfer"},{"context":"business"},{"originAccount":"Another"}):
            with self.assertRaises(ApiError):
                parse_update({"gmailMessageId":"fixture-message","version":"snapshot-v1","review":change})


if __name__ == "__main__":
    unittest.main()
