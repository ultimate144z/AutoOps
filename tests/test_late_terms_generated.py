"""Generated clauses with known terms. A reader may decline a clause, but it must never return different terms."""

import random
import unittest
from decimal import Decimal

from services.autoops.autoops.late_terms import LateCreditTerms, TermReading, read_patterns, resolve_reading


UNITS = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = {20: "twenty", 30: "thirty", 40: "forty", 50: "fifty"}


def words(number: int) -> str:
    if number < 20:
        return UNITS[number]
    ten, unit = number // 10 * 10, number % 10
    return TENS[ten] + (f"-{UNITS[unit]}" if unit else "")


def ordinal(number: int) -> str:
    return f"{number}{'th' if 10 <= number % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(number % 10, 'th')}"


# Each limit uses {n} for the stated number. The second value is the grace period that follows from it.
LIMITS = (
    ("more than {n} days late", 0), ("over {n} days late", 0), ("later than {n} days after the due date", 0), ("{n} or more days late", -1),
    ("at least {n} days late", -1), ("no fewer than {n} days late", -1), ("late by more than {n} calendar days", 0),
    ("delayed beyond {n} days", 0), ("not delivered within {n} days of the due date", 0), ("late for {n} days or longer", -1),
)
CREDITS = (("{p}%", str), ("{p} per cent", str), ("{p} percent ({p}%)", str))
SHAPES = (
    "Goods {limit} earn a {credit} credit on their price.", "A {credit} credit applies to the price of goods {limit}.",
    "The buyer receives {credit} off the price of any goods {limit}.", "If goods are {limit}, their price falls by {credit}.",
)
# None of these sentences changes the credit. Several contain numbers that a careless reader would pick up.
EXTRAS = (
    "", "Claims close after {x} days.", "Invoices are payable within {x} days.", "Sales tax of {x}% is added to each invoice.",
    "Late payment bears interest at {x}% after {y} days.", "A discount of {x}% applies if paid within {y} days.",
    "Either party may end this agreement with {x} days' notice.", "Records are kept for {x} months.", "See clause {x} for packaging.",
    "Clause {x}.{y} covers risk.", "Goods are inspected within {x} days of receipt.", "The warranty runs for {x} months.",
    "Prices are fixed for {x} weeks.", "Deposits of {x}% are due with each order.", "Orders under {x} units ship together.",
)


def clauses(count: int, seed: int):
    rng = random.Random(seed)
    for _ in range(count):
        number, percent = rng.randint(1, 45), rng.choice(["0.5", "1", "1.25", "2", "2.5", "3", "4", "6.75", "10", "12"])
        limit, change = rng.choice(LIMITS)
        shown = rng.choice([str(number), words(number), f"{words(number)} ({number})"])
        extras = [rng.choice(EXTRAS).format(x=rng.randint(2, 60), y=rng.randint(2, 60)) for _ in range(2)]
        core = rng.choice(SHAPES).format(limit=limit.format(n=shown), credit=rng.choice(CREDITS)[0].format(p=percent))
        text = " ".join(part for part in (extras[0], core, extras[1]) if part)
        yield text, LateCreditTerms(number + change, Decimal(percent)), TermReading(f"{number} days", f"{percent}%")


class GeneratedClauseTests(unittest.TestCase):
    def test_generated_clauses_are_read_correctly_or_declined(self):
        read = {"patterns": 0, "quotes": 0}
        total = 4_000
        for text, terms, quotes in clauses(total, seed=20261231):
            for name, result in (("patterns", read_patterns(text)), ("quotes", resolve_reading(text, quotes))):
                if result is not None:
                    self.assertEqual(result, terms, f"{name}: {text}")
                    read[name] += 1
        # Declining everything would also avoid mistakes, so the test requires most of these plain clauses to be read.
        self.assertGreater(min(read.values()) / total, 0.8, read)

    def test_a_reader_that_points_at_an_unrelated_number_cannot_change_the_terms(self):
        rng = random.Random(7)
        for text, terms, _ in clauses(1_500, seed=11):
            quotes = TermReading(f"{rng.randint(1, 60)} days", f"{rng.randint(1, 25)}%")
            with self.subTest(text=text, quotes=quotes):
                self.assertIn(resolve_reading(text, quotes), (None, terms))


if __name__ == "__main__":
    unittest.main()
