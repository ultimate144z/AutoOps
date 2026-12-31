import unittest
from decimal import Decimal

from services.autoops.autoops.late_terms import (LateCreditTerms, TermReading, parse_days, parse_percent, read_patterns,
                                                 read_template, resolve_reading)


CLAUSE = "Goods arriving five or more days late carry a credit of 2.5% on their price. Claims close after 30 days."


def reading(days="five or more days", percent="2.5%"):
    return TermReading(days, percent)


class NumberParsingTests(unittest.TestCase):
    def test_days_are_read_from_digits_words_ordinals_and_weeks(self):
        for text, expected in {
            "more than 4 days": 4, "ten days": 10, "the sixth day": 6, "a 5-day window": 5, "one week": 7, "a week": 7,
            "two weeks": 14, "a fortnight": 14, "twenty-one days": 21, "the 3rd day": 3, "the twenty-first day": 21,
            "day 9": 9, "eight (8) days": 8,
        }.items():
            with self.subTest(text=text):
                self.assertEqual(parse_days(text), expected)

    def test_percentages_are_read_from_symbols_words_fractions_and_basis_points(self):
        for text, expected in {
            "2%": "2", "1.5 per cent": "1.5", "three percent": "3", "one and a half percent": "1.5",
            "two and a quarter per cent": "2.25", "half a percent": "0.5", "one half of one percent": "0.5",
            "a quarter of one percent": "0.25", "three quarters of a percent": "0.75", "75 basis points": "0.75",
            "twelve percent": "12",
        }.items():
            with self.subTest(text=text):
                self.assertEqual(parse_percent(text), Decimal(expected))

    def test_text_with_no_number_or_several_numbers_has_no_value(self):
        for text in ("late goods", "5 days or 10 days", "", "2 months", "eight (9) days"):
            self.assertIsNone(parse_days(text), text)
        for text in ("a credit", "2% or 3%", "USD 25", ""):
            self.assertIsNone(parse_percent(text), text)


class ReadingVerificationTests(unittest.TestCase):
    def test_code_derives_both_terms_from_the_words_a_reader_points_at(self):
        self.assertEqual(resolve_reading(CLAUSE, reading()), LateCreditTerms(4, Decimal("2.5")))

    def test_a_reader_may_restate_a_number_that_the_clause_contains(self):
        self.assertEqual(resolve_reading(CLAUSE, reading(days="5 days late", percent="2.5 percent")),
                         LateCreditTerms(4, Decimal("2.5")))

    def test_the_contract_wording_decides_whether_the_named_day_earns_credit(self):
        for wording, grace in {"more than 5 days late": 5, "at least 5 days late": 4, "late by 5 days or more": 4,
                               "beyond a grace period of 5 days": 5, "over 5 days late": 5}.items():
            with self.subTest(wording=wording):
                clause = f"Goods that are {wording} earn a 2% credit."
                self.assertEqual(resolve_reading(clause, TermReading("5 days", "2%")).grace_days, grace)
        self.assertIsNone(resolve_reading("Goods 5 days late earn a 2% credit.", TermReading("5 days", "2%")))

    def test_any_delay_needs_a_clause_without_a_day_limit(self):
        quote = TermReading("late goods", "2%")
        self.assertEqual(resolve_reading("Late goods earn a 2% credit.", quote), LateCreditTerms(0, Decimal("2")))
        self.assertIsNone(resolve_reading("Late goods earn a 2% credit after 5 days.", quote))
        self.assertIsNone(resolve_reading("Late goods earn a 2% credit after the agreed tolerance.", quote))

    def test_numbers_missing_from_the_clause_are_rejected(self):
        self.assertIsNone(resolve_reading(CLAUSE, reading(days="six or more days")))
        self.assertIsNone(resolve_reading(CLAUSE, reading(percent="3%")))
        self.assertIsNone(resolve_reading(CLAUSE, reading(percent="5%")))
        self.assertIsNone(resolve_reading("Goods over 15 days late earn 2%.", TermReading("5 days", "2%")))

    def test_an_unrelated_number_is_rejected_even_when_the_reader_selects_it(self):
        self.assertIsNone(resolve_reading(CLAUSE, reading(days="after 30 days")))

    def test_clauses_the_calculator_cannot_apply_are_rejected_whatever_the_reader_says(self):
        for clause in (
            "Goods more than 5 days late earn 2% for each day of delay.",
            "Goods more than 5 business days late earn a 2% credit.",
            "Goods more than 5 days late earn a 2% credit, rising to 4% after 10 days.",
            "Goods more than 5 days late earn 2% of the whole order.",
            "Goods more than 5 days late may at the seller's discretion earn 2%.",
        ):
            with self.subTest(clause=clause):
                self.assertIsNone(resolve_reading(clause, TermReading("more than 5 days", "2%")))

    def test_values_outside_the_supported_range_are_rejected(self):
        self.assertIsNone(resolve_reading("Goods more than 90 days late earn 2%.", TermReading("90 days", "2%")))
        self.assertIsNone(resolve_reading("Goods more than 5 days late earn 60%.", TermReading("5 days", "60%")))


    def test_the_first_day_that_earns_credit_is_read_from_many_forms(self):
        for clause, grace in {
            "Goods a week late or worse earn a 2% credit.": 6,
            "Goods delivered 9 or more days past the promised date earn a 2% credit.": 8,
            "Goods delivered 9 or more days after the date on the order earn a 2% credit.": 8,
            "From day 9 of the delay the price of late goods falls by 2%.": 8,
            "Goods that arrive late on day 9 or afterwards earn a 2% credit.": 8,
            "Upon the ninth day of delay a 2% credit falls due.": 8,
            "From the very first day of delay a 2% credit falls due.": 0,
            "Goods not handed over by the end of the ninth day after the agreed date earn a 2% credit.": 9,
            "The price stands if goods land no more than 9 days after their planned date. Later goods earn 2%.": 9,
            "We allow nine (9) days of slippage. After that late goods earn 2%.": 9,
            "Nothing is owed for the first 9 days of delay. From day 10 late goods earn 2%.": 9,
            "There are 9 days of leeway after the due date. Past that, late goods earn 2%.": 9,
            "Goods are on time if received on or before the ninth day after the due date. Late goods earn 2%.": 9,
            "Goods received no later than the day after the due date are on time. Later goods earn 2%.": 1,
            "Take 2% off if goods turn up on the ninth day after they were due, or any time after that.": 8,
            "Anything received after the due date earns a 2% credit.": 0,
            "We do not offer grace periods. If goods miss the promised date, take 2% off their price.": 0,
        }.items():
            with self.subTest(clause=clause):
                self.assertEqual(read_patterns(clause), LateCreditTerms(grace, Decimal("2")))

    def test_unrelated_periods_and_percentages_do_not_block_a_reading(self):
        for extra in ("Records are kept for 18 months.", "Unclaimed credits lapse after 6 months.",
                      "Sales tax of 8% is added to each invoice.", "Invoices carry a 1% discount if paid within 10 days."):
            with self.subTest(extra=extra):
                self.assertEqual(read_patterns(f"Goods over 5 days late earn a 2% credit. {extra}"), LateCreditTerms(5, Decimal("2")))
        self.assertIsNone(read_patterns("Goods over a month late earn a 2% credit."))

    def test_a_credit_with_no_day_limit_needs_plain_wording(self):
        quote = TermReading("late goods", "2%")
        for clause in ("Late goods earn a 2% credit. There is no grace period.",
                       "Late goods earn a 2% credit. Claims close after 30 days."):
            with self.subTest(clause=clause):
                self.assertEqual(resolve_reading(clause, quote), LateCreditTerms(0, Decimal("2")))
        for clause in ("Seriously late goods earn a 2% credit.", "Goods earn a 2% credit after a prolonged delay.",
                       "Late goods earn a 2% credit after a reasonable time.", "Goods a month late earn a 2% credit."):
            with self.subTest(clause=clause):
                self.assertIsNone(resolve_reading(clause, quote))

    def test_words_with_a_second_meaning_do_not_block_a_reading(self):
        for clause in ("Goods handed over at least 6 days late earn a 2% credit.",
                       "Goods 6 or more days late earn a 2% credit. Delivery slips are kept for 12 months.",
                       "Goods 6 or more days late are subject to a credit of 2%.",
                       "Goods earn a 2% credit, provided that the delay is no less than 6 days."):
            with self.subTest(clause=clause):
                self.assertEqual(read_patterns(clause), LateCreditTerms(5, Decimal("2")))
        self.assertIsNone(read_patterns("Goods over 5 days late earn 2%, provided that the buyer has paid every invoice."))

    def test_a_price_that_stays_payable_is_turned_into_the_credit(self):
        for clause in ("Goods over 5 days late are paid for at 97.5% of their price.",
                       "For goods over 5 days late the buyer will pay 97.5% of the agreed price."):
            with self.subTest(clause=clause):
                terms = LateCreditTerms(5, Decimal("2.5"))
                self.assertEqual(read_patterns(clause), terms)
                self.assertEqual(resolve_reading(clause, TermReading("over 5 days late", "97.5%")), terms)
        self.assertIsNone(read_patterns("Goods over 5 days late are credited at 97.5% of their price."))

    def test_optional_conditional_and_refused_credits_are_rejected(self):
        for clause in (
            "Goods over 5 days late may, if the seller wishes, be offered a 2% credit.",
            "The seller may choose to grant a 2% credit on goods over 5 days late.",
            "The seller has no obligation to give the usual 2% credit on goods over 5 days late.",
            "Goods over 5 days late earn 2% if the buyer can prove that it lost sales.",
            "Goods over 5 days late earn 2%, subject to an inspection of the carrier's records.",
            "Goods over 5 days late earn 50 dollars. Early payment earns 2%.",
            "Goods over 5 days late earn 2%, provided the buyer is not in arrears.",
            "For goods over 5 days late the parties will discuss a credit, with 2% as a guide.",
            "Goods over 5 days late earn 2% once both sides have signed an agreement.",
            "Goods over 5 days late do not entitle the buyer to the 2% credit.",
        ):
            with self.subTest(clause=clause):
                self.assertIsNone(read_patterns(clause))
                self.assertIsNone(resolve_reading(clause, TermReading("over 5 days late", "2%")))


class HostileAndUnusualNumberTests(unittest.TestCase):
    """Number formats that once produced a confident wrong reading."""

    def test_part_of_a_longer_number_is_never_read_as_the_whole(self):
        for clause in (
            "Goods over 5 days late earn a 2,5% credit.", "Goods over 5 days late earn a 2-3% credit.",
            "Goods over 5 days late earn a 2\u20133% credit.", "Goods over 5 days late earn a 2 to 3% credit.",
            "Goods over 5 days late earn a credit of two or three percent.", "Goods more than 3-5 days late earn a 2% credit.",
            "Goods more than 3 to 5 days late earn a 2% credit.", "Goods more than 1,005 days late earn a 2% credit.",
            "Goods more than one hundred and five days late earn a 2% credit.", "Goods over 5 days late earn a 7/3% credit.",
        ):
            with self.subTest(clause=clause):
                self.assertIsNone(read_patterns(clause))
                self.assertIsNone(resolve_reading(clause, TermReading("over 5 days late", "3%")))

    def test_written_fractions_are_read_exactly(self):
        for text, expected in {"1 1/2%": "1.5", "1-1/2 per cent": "1.5", "3/4%": "0.75", "2 1/4%": "2.25", "1/8 percent": "0.125"}.items():
            with self.subTest(text=text):
                self.assertEqual(read_patterns(f"Goods over 5 days late earn a {text} credit."), LateCreditTerms(5, Decimal(expected)))

    def test_refusals_extra_charges_and_interest_are_not_credits(self):
        for clause in (
            "Goods over 5 days late do not earn the 2% credit.", "Goods over 5 days late will not receive a 2% credit.",
            "Goods over 5 days late earn a 2% surcharge.", "Goods over 5 days late cost the buyer 2% more.",
            "Goods over 5 days late earn a credit at 8% per annum.", "Goods over 5 days late earn a 2% credit per month.",
            "Late payment bears interest at 8% after 30 days.", "Overdue invoices more than 30 days late are charged 2%.",
        ):
            with self.subTest(clause=clause):
                self.assertIsNone(read_patterns(clause))
                self.assertIsNone(resolve_reading(clause, TermReading("over 5 days late", "2%")))
        self.assertEqual(read_patterns("Goods over 5 days late earn a 2% credit. Late payment bears interest at 8% after 30 days."),
                         LateCreditTerms(5, Decimal("2")))


class DeterministicReaderTests(unittest.TestCase):
    def test_template_reader_accepts_only_the_two_known_wordings(self):
        base = "Late delivery service credit Deliveries more than 2 days overdue earn a one percent credit on affected goods."
        amended = "Amended late delivery credit A receipt more than four days overdue earns a two percent credit."
        self.assertEqual(read_template(base), LateCreditTerms(2, Decimal("1")))
        self.assertEqual(read_template(amended), LateCreditTerms(4, Decimal("2")))
        self.assertIsNone(read_template(CLAUSE))

    def test_pattern_reader_handles_common_wording(self):
        self.assertEqual(read_patterns("Goods over 6 days late earn a 2% credit."), LateCreditTerms(6, Decimal("2")))
        self.assertEqual(read_patterns(CLAUSE), LateCreditTerms(4, Decimal("2.5")))
        self.assertEqual(read_patterns("Any late delivery earns a credit of one percent."), LateCreditTerms(0, Decimal("1")))
        self.assertIsNone(read_patterns("Goods over 6 days late earn 2% per day."))


if __name__ == "__main__":
    unittest.main()
