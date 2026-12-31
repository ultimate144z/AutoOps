import unittest
from decimal import Decimal

from eval.term_eval import Case, combine, load_cases, outcome, summarize, unchecked_terms
from services.autoops.autoops.late_terms import LateCreditTerms, TermReading


YES = Case("A", "text", LateCreditTerms(4, Decimal("2.5")), None)
NO = Case("B", "text", None, "accrual")


class TermScoringTests(unittest.TestCase):
    def test_each_result_has_one_outcome(self):
        self.assertEqual(outcome(YES, LateCreditTerms(4, Decimal("2.50"))), "correct")
        self.assertEqual(outcome(YES, LateCreditTerms(5, Decimal("2.5"))), "wrong")
        self.assertEqual(outcome(YES, None), "missed")
        self.assertEqual(outcome(NO, LateCreditTerms(4, Decimal("2.5"))), "wrong")
        self.assertEqual(outcome(NO, None), "declined")

    def test_summary_separates_safe_misses_from_wrong_readings(self):
        summary = summarize([(YES, YES.terms), (YES, None), (NO, None), (NO, YES.terms)])
        self.assertEqual((summary["supported_read_correctly"], summary["supported"]), (1, 2))
        self.assertEqual((summary["wrong_readings"], summary["clauses"]), (1, 4))
        self.assertEqual((summary["unsupported_declined"], summary["unsupported"]), (1, 2))

    def test_a_second_reader_can_veto_and_a_fallback_cannot(self):
        a, b = LateCreditTerms(4, Decimal("2")), LateCreditTerms(5, Decimal("2"))
        self.assertEqual(combine("fallback", a, b, None), a)
        self.assertEqual(combine("fallback", None, b, None), b)
        self.assertEqual(combine("fallback", a, None, "model_declined"), a)
        self.assertEqual(combine("second reader", a, a, None), a)
        self.assertEqual(combine("second reader", None, b, None), b)
        self.assertEqual(combine("second reader", a, None, "rejected_by_checks"), a)
        self.assertIsNone(combine("second reader", a, b, None))
        for note in ("model_declined", "reader_unavailable"):
            self.assertIsNone(combine("second reader", a, None, note))

    def test_the_unchecked_arm_uses_the_numbers_the_model_gave(self):
        self.assertEqual(unchecked_terms(TermReading("5 days", "2.5%", model_grace_days=5)), LateCreditTerms(5, Decimal("2.5")))
        self.assertIsNone(unchecked_terms(TermReading("5 days", "2.5%")))
        self.assertIsNone(unchecked_terms(TermReading("5 days", "a credit", model_grace_days=5)))
        self.assertIsNone(unchecked_terms(None))

    def test_development_labels_follow_the_published_format(self):
        cases = load_cases("development")
        self.assertEqual((len(cases), sum(case.terms is not None for case in cases)), (40, 24))


if __name__ == "__main__":
    unittest.main()
