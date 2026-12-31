import unittest
from xml.etree import ElementTree

from scripts.seed_data import generate


class SeedDataTests(unittest.TestCase):
    def test_same_seed_is_reproducible_and_mutations_have_separate_labels(self):
        data, labels = generate(20261230, 24)
        self.assertEqual((data, labels), generate(20261230, 24))
        self.assertNotEqual(data, generate(41, 24)[0])
        self.assertEqual(len({case["invoice"]["id"] for case in data}), 24)
        self.assertEqual({case["invoice"]["id"] for case in data}, {row["invoice_id"] for row in labels})
        for case, label in zip(data, labels, strict=True):
            self.assertNotIn("exception_types", case)
            invoice, order = case["invoice"], case["purchase_order"]
            invoice_line, order_line = invoice["lines"][0], order["lines"][0]
            self.assertEqual(invoice["total"], invoice_line["quantity"] * invoice_line["unitPrice"])
            xml = case["goods_receipt_xml"]
            if xml is None:
                self.assertEqual(label["mutation"], "missing_receipt")
            else:
                idoc = ElementTree.fromstring(xml)
                self.assertEqual(idoc.findtext(".//EBELN"), order["id"])
                self.assertEqual(idoc.findtext(".//MATNR"), order_line["itemId"])
