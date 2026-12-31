import json
import random
import unittest
from dataclasses import replace
from datetime import date
from decimal import Decimal, localcontext
from pathlib import Path

from services.autoops.autoops.domain import (
    GoodsMovement, Invoice, InvoiceLine, LineKey, MatchContext, MatchingPolicy, MovementKind,
    OrderLine, OrderStatus, PriorInvoice, PurchaseOrder, Tolerances,
)
from services.autoops.autoops.matcher import ExceptionType, match


CATALOG = Path(__file__).resolve().parents[1] / "eval/cases/curated/invoice-exceptions.json"
D = Decimal


def build_case(defaults, inputs):
    po_data = defaults["purchase_order"] | inputs.get("purchase_order", {})
    invoice_data = defaults["invoice"] | inputs.get("invoice", {})
    purchase_key = LineKey(po_data["id"], po_data["line_id"])
    purchase_order = PurchaseOrder(
        po_data["id"], po_data.get("vendor_id", defaults["vendor_id"]),
        po_data.get("currency", defaults["currency"]), OrderStatus(po_data["status"]),
        date.fromisoformat(po_data["order_date"]), date.fromisoformat(po_data["expected_date"]),
        (
            OrderLine(
                po_data["line_id"], po_data["item_class"], D(po_data["quantity"]),
                D(po_data["unit_price"]), po_data["uom"],
                {unit: D(factor) for unit, factor in po_data["uom_factors"].items()},
            ),
        ),
        D(po_data["tax_rate_pct"]), D(po_data["freight_limit"]),
    )
    reference = (
        LineKey(invoice_data["reference"], invoice_data["line_id"])
        if invoice_data["reference"] and invoice_data["line_id"] else None
    )
    invoice = Invoice(
        invoice_data["id"], invoice_data["number"], invoice_data.get("vendor_id", defaults["vendor_id"]),
        invoice_data.get("currency", defaults["currency"]), date.fromisoformat(invoice_data["invoice_date"]),
        (
            InvoiceLine(
                reference, D(invoice_data["quantity"]), D(invoice_data["unit_price"]),
                invoice_data["uom"], D(invoice_data["line_total"]),
            ),
        ),
        D(invoice_data["tax"]), D(invoice_data["freight"]), D(invoice_data["total"]),
        invoice_data.get("note", ""),
        int(invoice_data["payment_terms"].split("/")[1].split()[0]) if "payment_terms" in invoice_data else None,
    )
    movements = tuple(
        GoodsMovement(
            purchase_key, D(receipt["quantity"]), receipt["uom"],
            MovementKind(receipt["kind"]), date.fromisoformat(receipt["date"]),
        )
        for receipt in inputs.get("goods_receipts", defaults["goods_receipts"])
    )
    history = []
    for earlier in inputs.get("earlier_invoices", defaults["earlier_invoices"]):
        line = InvoiceLine(purchase_key, D(earlier["quantity"]), D(po_data["unit_price"]), po_data["uom"], D(earlier["total"]))
        previous = Invoice(
            earlier["id"], earlier["number"], earlier.get("vendor_id", defaults["vendor_id"]), defaults["currency"],
            date.fromisoformat(earlier["invoice_date"]), (line,), D(0), D(0), D(earlier["total"]),
        )
        history.append(PriorInvoice(previous, (line,) if earlier["status"] == "RELEASED" else ()))
    context = MatchContext(
        date.fromisoformat(inputs.get("as_of", invoice_data["invoice_date"])), (purchase_order,),
        movements, tuple(history), inputs.get("bank_details_changed", False),
        date.fromisoformat(inputs["proposed_payment_date"]) if "proposed_payment_date" in inputs else None,
    )
    return invoice, context


class MatchGoldenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = json.loads(CATALOG.read_text(encoding="utf-8"))

    def test_curated_cases(self):
        for case in self.catalog["cases"]:
            with self.subTest(case=case["id"], description=case["description"]):
                invoice, context = build_case(self.catalog["defaults"], case["inputs"])
                result = match(invoice, context)
                expected = case["expected"]
                self.assertEqual([kind.value for kind in result.exception_types], expected["exception_types"])
                self.assertEqual(result.auto_release, expected["auto_release"])
                for key, value in expected.get("computed_assertions", {}).items():
                    observed = {
                        "available_quantity": result.lines[0].available_quantity,
                        "price_variance_pct": result.lines[0].price_variance_pct[0],
                        "reconciled_total": result.reconciled_total,
                    }
                    self.assertEqual(observed[key], D(value), key)


class MatchInvariantTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        defaults = json.loads(CATALOG.read_text(encoding="utf-8"))["defaults"]
        cls.invoice, cls.context = build_case(defaults, {})

    def test_split_invoice_cannot_spend_each_lines_full_available_balance(self):
        line = replace(self.invoice.lines[0], quantity=D(60), line_total=D("600.00"))
        invoice = replace(self.invoice, lines=(line, line), total=D("1200.00"))
        evidence = match(invoice, self.context)
        self.assertEqual(evidence.exception_types, (ExceptionType.OVER_INVOICED,))
        self.assertEqual(evidence.lines[0].invoiced_quantity, D(120))

    def test_missing_currency_conversion_never_compares_unit_prices(self):
        changed_line = replace(self.invoice.lines[0], unit_price=D(999), line_total=D(99900))
        invoice = replace(self.invoice, currency="GBP", lines=(changed_line,), total=D(99900))
        result = match(invoice, self.context)
        self.assertEqual(result.exception_types, (ExceptionType.CURRENCY,))
        self.assertEqual(result.lines[0].price_variance_pct, ())

    def test_po_owned_by_another_vendor_does_not_produce_evidence(self):
        order = replace(self.context.orders[0], vendor_id="V-888")
        result = match(self.invoice, replace(self.context, orders=(order,)))
        self.assertEqual(result.exception_types, (ExceptionType.PURCHASE_ORDER,))
        self.assertEqual(result.lines, ())

    def test_receipt_after_assessment_date_cannot_release_invoice(self):
        future = replace(self.context.movements[0], posted_on=date(2026, 2, 4))
        result = match(self.invoice, replace(self.context, movements=(future,)))
        self.assertEqual(result.exception_types, (ExceptionType.MISSING_RECEIPT,))
        self.assertFalse(result.auto_release)

    def test_goods_rejection_does_not_decrease_separately_recorded_accepted_quantity(self):
        rejected = replace(self.context.movements[0], kind=MovementKind.REJECTION, quantity=D(12))
        result = match(self.invoice, replace(self.context, movements=(*self.context.movements, rejected)))
        self.assertEqual(result.lines[0].available_quantity, D(100))
        self.assertEqual(result.lines[0].rejected_quantity, D(12))
        self.assertEqual(result.exception_types, (ExceptionType.REJECTED_GOODS,))
        self.assertFalse(result.auto_release)

    def test_duplicate_invoice_is_scoped_to_vendor(self):
        original = replace(self.invoice, invoice_id="INV-000", vendor_id="V-888")
        result = match(self.invoice, replace(self.context, history=(PriorInvoice(original, original.lines),)))
        self.assertTrue(result.auto_release)

    def test_possible_duplicate_checks_dates_currency_and_line_references(self):
        other = replace(self.invoice, invoice_id="INV-000", invoice_number="AP-OTHER", total=D("1000.01"))
        matching_context = replace(self.context, history=(PriorInvoice(other),))
        self.assertEqual(match(self.invoice, matching_context).exception_types, (ExceptionType.DUPLICATE,))
        distant = replace(other, issued_on=date(2026, 1, 30))
        differing_currency = replace(other, currency="CAD")
        for record in (distant, differing_currency):
            with self.subTest(record=record):
                different = replace(self.context, history=(PriorInvoice(record),))
                self.assertTrue(match(self.invoice, different).auto_release)

    def test_policy_override_precedence(self):
        invoice_line = replace(self.invoice.lines[0], unit_price=D("10.10"), line_total=D("1010.00"))
        invoice = replace(self.invoice, lines=(invoice_line,), total=D("1010.00"))
        item_policy = MatchingPolicy(by_item_class={"FASTENERS": Tolerances(price_pct=D("0.50"))})
        self.assertEqual(match(invoice, self.context, item_policy).exception_types, (ExceptionType.PRICE_VARIANCE,))
        vendor_policy = replace(item_policy, by_vendor={invoice.vendor_id: Tolerances(price_pct=D("1"))})
        self.assertTrue(match(invoice, self.context, vendor_policy).auto_release)

    def test_price_variance_does_not_depend_on_decimal_context(self):
        unit_price = D("10.200001")
        line = replace(self.invoice.lines[0], unit_price=unit_price, line_total=D("1020.00"))
        invoice = replace(self.invoice, lines=(line,), total=D("1020.00"))
        with localcontext() as context:
            context.prec = 3
            self.assertEqual(match(invoice, self.context).exception_types, (ExceptionType.PRICE_VARIANCE,))

    def test_exact_threshold_only_releases_if_both_totals_are_within_it(self):
        policy = MatchingPolicy(auto_release_limit=D("1000.00"))
        self.assertTrue(match(self.invoice, self.context, policy).auto_release)
        higher = replace(self.invoice, total=D("1000.01"))
        result = match(higher, self.context, policy)
        self.assertEqual(result.exception_types, ())
        self.assertFalse(result.auto_release)

    def test_all_nonblank_notes_are_excluded_from_auto_release(self):
        for note in ("Reference attached.", "Approved b\u200by phone.", "\u202e"):
            with self.subTest(note=note):
                result = match(replace(self.invoice, note=note), self.context)
                self.assertTrue(result.requires_note_review)
                self.assertFalse(result.auto_release)
                if note.startswith("Approved"):
                    self.assertEqual(result.exception_types, (ExceptionType.AMBIGUOUS_NOTE,))

    def test_reserved_and_returned_quantity_cannot_be_negative_available(self):
        returned = replace(self.context.movements[0], kind=MovementKind.RETURN, quantity=D(99))
        prior_line = replace(self.invoice.lines[0], quantity=D(2), line_total=D(20))
        prior = replace(self.invoice, invoice_id="INV-099", invoice_number="AP-099", lines=(prior_line,), total=D(20))
        context = replace(self.context, movements=(*self.context.movements, returned), history=(PriorInvoice(prior, (prior_line,)),))
        result = match(self.invoice, context)
        self.assertIn(ExceptionType.OVER_INVOICED, result.exception_types)
        self.assertEqual(result.lines[0].available_quantity, D(0))

    def test_illustrative_tax_uses_shown_currency_and_excludes_freight(self):
        order = replace(self.context.orders[0], tax_rate_pct=D("8.25"), freight_limit=D("12.50"))
        invoice = replace(self.invoice, tax=D("82.50"), freight=D("12.50"), total=D("1095.00"))
        context = replace(self.context, orders=(order,))
        self.assertTrue(match(invoice, context).auto_release)
        unsupported_tax = replace(invoice, tax=D("84.00"), total=D("1096.50"))
        self.assertEqual(match(unsupported_tax, context).exception_types, (ExceptionType.RECONCILIATION,))

    def test_multiple_orders_share_a_single_invoice_without_sharing_receipts(self):
        line = self.invoice.lines[0]
        order = replace(self.context.orders[0], order_id="PO-018")
        new_key = LineKey("PO-018", "0010")
        second_line = replace(line, reference=new_key)
        invoice = replace(self.invoice, lines=(line, second_line), total=D("2000.00"))
        context = replace(self.context, orders=(*self.context.orders, order))
        self.assertEqual(match(invoice, context).exception_types, (ExceptionType.MISSING_RECEIPT,))
        second_receipt = replace(self.context.movements[0], reference=new_key)
        context = replace(context, movements=(*context.movements, second_receipt))
        self.assertTrue(match(invoice, context).auto_release)

    def test_scaling_quantities_preserves_matching_class_over_seeded_partitions(self):
        rng = random.Random(20261230)
        for _ in range(300):
            ordered = rng.randint(1, 100)
            received = rng.randint(1, ordered)
            billed = rng.randint(1, 130)
            scale = rng.randint(2, 20)
            results = []
            for multiplier in (1, scale):
                line = replace(self.invoice.lines[0], quantity=D(billed * multiplier), line_total=D(billed * multiplier * 10))
                invoice = replace(self.invoice, lines=(line,), total=line.line_total)
                po_line = replace(self.context.orders[0].lines[0], quantity=D(ordered * multiplier))
                order = replace(self.context.orders[0], lines=(po_line,))
                movement = replace(self.context.movements[0], quantity=D(received * multiplier))
                result = match(invoice, replace(self.context, orders=(order,), movements=(movement,)))
                results.append(result.exception_types)
            with self.subTest(ordered=ordered, received=received, billed=billed, scale=scale):
                self.assertEqual(*results)

    def test_invalid_monetary_values_are_rejected(self):
        for invalid in (D("NaN"), D("Infinity"), D("-0.01"), D("0.001"), 0.01):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                replace(self.invoice, total=invalid)
