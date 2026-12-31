import json
import unittest
from decimal import Decimal
from pathlib import Path


CATALOG = Path(__file__).resolve().parents[1] / "eval/cases/curated/invoice-exceptions.json"
ACTIONS = {
    "RELEASE_FOR_PAYMENT", "HOLD_INVOICE", "SHORT_PAY", "REQUEST_CREDIT_MEMO",
    "REQUEST_VENDOR_CLARIFICATION", "ESCALATE_TO_HUMAN", "REJECT_INVOICE",
}
EXCEPTION_TYPES = {f"E{number:02d}" for number in range(1, 18)}


class CuratedCaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = json.loads(CATALOG.read_text(encoding="utf-8"))

    def test_schema_and_authorship(self):
        self.assertEqual(self.catalog["schema_version"], 1)
        self.assertEqual(self.catalog["source"], "curated")
        self.assertEqual(self.catalog["author"], "coding_agent")
        self.assertGreaterEqual(len(self.catalog["cases"]), 20)
        self.assertIn("goods_receipts", self.catalog["defaults"])

    def test_case_contract_and_coverage(self):
        case_ids = set()
        categories = set()
        covered_types = set()
        for case in self.catalog["cases"]:
            with self.subTest(case=case["id"]):
                expected = case["expected"]
                self.assertRegex(case["id"], r"^CUR-\d{3}$")
                self.assertNotIn(case["id"], case_ids)
                case_ids.add(case["id"])
                self.assertNotIn(case["category"], categories)
                categories.add(case["category"])
                self.assertTrue(case["description"].strip())
                self.assertIsInstance(case["inputs"], dict)
                exceptions = expected["exception_types"] + expected.get("policy_exception_types", [])
                self.assertEqual(len(exceptions), len(set(exceptions)))
                self.assertLessEqual(set(exceptions), EXCEPTION_TYPES)
                covered_types.update(exceptions)

                allowed = set(expected["allowed_actions"])
                forbidden = set(expected.get("forbidden_actions", []))
                self.assertTrue(allowed)
                self.assertLessEqual(allowed | forbidden, ACTIONS)
                self.assertFalse(allowed & forbidden)
                self.assertIsInstance(expected["auto_release"], bool)
                if expected["auto_release"]:
                    self.assertFalse(exceptions)
                    self.assertEqual(allowed, {"RELEASE_FOR_PAYMENT"})

                clauses = {clause["id"] for clause in case["inputs"].get("clauses", [])}
                self.assertLessEqual(set(expected.get("must_cite_clauses", [])), clauses)
                for value in expected.get("computed_assertions", {}).values():
                    self.assertIsInstance(value, str)
                    self.assertTrue(Decimal(value).is_finite())
        self.assertEqual(covered_types, EXCEPTION_TYPES)
