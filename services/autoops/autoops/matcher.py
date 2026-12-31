"""Deterministic three-way matching over an ERP snapshot."""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Context, Decimal, localcontext
from enum import Enum

from .domain import (
    CENT, ZERO, GoodsMovement, Invoice, InvoiceLine, LineKey, MatchContext,
    MatchingPolicy, MovementKind, OrderLine, OrderStatus, PriorInvoice,
    PurchaseOrder, Tolerances,
)


HUNDRED = Decimal(100)
MATCH_PRECISION = Context(prec=100, rounding=ROUND_HALF_UP)
POLICY = MatchingPolicy()
OFF_SYSTEM_AGREEMENT = re.compile(
    r"\b(?:approved|authorized|agreed)\s+(?:over|by|via|on)\s+"
    r"(?:the\s+)?(?:phone|call|email|text|whatsapp)\b|\bverbal\s+approval\b"
)


class ExceptionType(str, Enum):
    PRICE_VARIANCE = "E01"
    OVER_INVOICED = "E02"
    PARTIAL_INVOICE = "E03"
    MISSING_RECEIPT = "E04"
    PARTIAL_RECEIPT = "E05"
    PURCHASE_ORDER = "E06"
    DUPLICATE = "E07"
    UNIT = "E08"
    CURRENCY = "E09"
    RECONCILIATION = "E10"
    LATE_DELIVERY = "E11"
    CONTRACT_AMENDMENT = "E12"
    EARLY_PAYMENT = "E13"
    BANK_DETAILS = "E14"
    REJECTED_GOODS = "E15"
    MULTIPLE = "E16"
    AMBIGUOUS_NOTE = "E17"


@dataclass(frozen=True)
class Finding:
    kind: ExceptionType
    reason: str
    reference: LineKey | None = None


@dataclass(frozen=True)
class LineEvidence:
    reference: LineKey
    ordered_quantity: Decimal
    received_quantity: Decimal
    reserved_quantity: Decimal
    invoiced_quantity: Decimal
    available_quantity: Decimal
    price_variance_pct: tuple[Decimal | None, ...]
    late_days: int
    rejected_quantity: Decimal


@dataclass(frozen=True)
class MatchResult:
    findings: tuple[Finding, ...]
    lines: tuple[LineEvidence, ...]
    reconciled_total: Decimal
    reported_total: Decimal
    auto_release_limit: Decimal
    requires_note_review: bool

    @property
    def exception_types(self) -> tuple[ExceptionType, ...]:
        kinds = {finding.kind for finding in self.findings}
        if len(kinds) > 1:
            kinds.add(ExceptionType.MULTIPLE)
        return tuple(sorted(kinds, key=lambda value: value.value))

    @property
    def status(self) -> str:
        return "EXCEPTION" if self.findings else "MATCH_CLEAN"

    @property
    def auto_release(self) -> bool:
        return (
            not self.findings
            and not self.requires_note_review
            and max(self.reconciled_total, self.reported_total) <= self.auto_release_limit
        )


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def line_extension(line: InvoiceLine) -> Decimal:
    return money(line.quantity * line.unit_price)


def _index_orders(orders: tuple[PurchaseOrder, ...]) -> dict[str, PurchaseOrder]:
    by_id = {order.order_id: order for order in orders}
    if len(by_id) != len(orders):
        raise ValueError("ERP snapshot contains duplicate purchase orders")
    return by_id


def _invoice_groups(lines: tuple[InvoiceLine, ...]) -> dict[LineKey | None, list[InvoiceLine]]:
    groups: dict[LineKey | None, list[InvoiceLine]] = defaultdict(list)
    for line in lines:
        groups[line.reference].append(line)
    return groups


def _match_history(
    invoice: Invoice,
    history: tuple[PriorInvoice, ...],
    as_of: date,
) -> tuple[dict[LineKey, list[InvoiceLine]], bool]:
    reserved: dict[LineKey, list[InvoiceLine]] = defaultdict(list)
    invoice_number = invoice.invoice_number.strip().casefold()
    references = {line.reference for line in invoice.lines}
    ids: set[str] = set()
    duplicate = False
    for entry in history:
        other = entry.invoice
        if other.vendor_id != invoice.vendor_id or other.invoice_id == invoice.invoice_id:
            continue
        if other.invoice_id in ids:
            raise ValueError("ERP snapshot contains duplicate invoice history entries")
        ids.add(other.invoice_id)
        if other.issued_on > as_of:
            continue
        exact = invoice_number == other.invoice_number.strip().casefold()
        near = (
            None not in references
            and invoice.currency == other.currency
            and abs((invoice.issued_on - other.issued_on).days) <= 2
            and abs(invoice.total - other.total) <= CENT
            and references == {line.reference for line in other.lines}
        )
        duplicate = duplicate or exact or near
        for line in entry.reserved_lines:
            if line.reference is None:
                raise ValueError("An ERP reservation must identify its purchase order line")
            reserved[line.reference].append(line)
    return reserved, duplicate


def _match_line(
    key: LineKey,
    invoice_lines: list[InvoiceLine],
    order_line: OrderLine,
    movements: list[GoodsMovement],
    reservations: list[InvoiceLine],
    order: PurchaseOrder,
    currency: str,
    tolerances: Tolerances,
    findings: list[Finding],
) -> LineEvidence | None:
    current_factors = [order_line.factor_for(line.unit) for line in invoice_lines]
    movement_factors = [order_line.factor_for(movement.unit) for movement in movements]
    history_factors = [order_line.factor_for(line.unit) for line in reservations]
    if None in current_factors or None in movement_factors or None in history_factors:
        findings.append(Finding(ExceptionType.UNIT, "missing_approved_unit_conversion", key))
        return None

    received = ZERO
    returned = ZERO
    rejected = ZERO
    late_days = 0
    has_receipt = False
    for movement, factor in zip(movements, movement_factors, strict=True):
        assert factor is not None  # noqa: S101 - narrows the type after the check above
        quantity = movement.quantity * factor
        if movement.kind == MovementKind.RECEIPT:
            has_receipt = True
            received += quantity
            late_days = max(late_days, (movement.posted_on - order.delivery_due_on).days)
        elif movement.kind == MovementKind.RETURN:
            returned += quantity
        else:
            rejected += quantity

    accepted = received - returned
    reserved = sum(
        (line.quantity * factor for line, factor in zip(reservations, history_factors, strict=True) if factor is not None),
        ZERO,
    )
    available = max(ZERO, accepted - reserved)
    billed = sum(
        (line.quantity * factor for line, factor in zip(invoice_lines, current_factors, strict=True) if factor is not None),
        ZERO,
    )
    if not has_receipt:
        findings.append(Finding(ExceptionType.MISSING_RECEIPT, "no_accepted_receipt_document", key))
    elif billed * HUNDRED > available * (HUNDRED + tolerances.quantity_over_pct):
        findings.append(Finding(ExceptionType.OVER_INVOICED, "exceeds_unreserved_received_quantity", key))
    elif billed < available:
        findings.append(Finding(ExceptionType.PARTIAL_INVOICE, "bills_part_of_available_quantity", key))

    if ZERO < accepted < order_line.quantity:
        findings.append(Finding(ExceptionType.PARTIAL_RECEIPT, "receipt_balance_below_order_quantity", key))
    if rejected:
        findings.append(Finding(ExceptionType.REJECTED_GOODS, "rejection_movement_present", key))
    if late_days:
        findings.append(Finding(ExceptionType.LATE_DELIVERY, "received_after_due_date_terms_pending", key))

    price_variances: list[Decimal | None] = []
    if currency == order.currency:
        for line, factor in zip(invoice_lines, current_factors, strict=True):
            assert factor is not None  # noqa: S101 - narrows the type after the check above
            expected = order_line.unit_price * factor
            variance = (line.unit_price - expected) * HUNDRED
            if expected:
                # Compare before division so display rounding never determines eligibility.
                exceeds = abs(variance) > expected * tolerances.price_pct
                price_variances.append((variance / expected).quantize(Decimal("0.000001")))
            else:
                exceeds = line.unit_price != ZERO
                price_variances.append(None if exceeds else ZERO)
            if exceeds:
                findings.append(Finding(ExceptionType.PRICE_VARIANCE, "unit_price_outside_tolerance", key))
    else:
        findings.append(Finding(ExceptionType.CURRENCY, "invoice_currency_differs_from_purchase_order", key))

    return LineEvidence(
        key, order_line.quantity, accepted, reserved, billed, available,
        tuple(price_variances), late_days, rejected,
    )


def _match_amounts(
    invoice: Invoice,
    orders: dict[str, PurchaseOrder],
    order_lines: dict[LineKey, OrderLine],
    policy: MatchingPolicy,
    findings: list[Finding],
) -> Decimal:
    default_tolerance = policy.for_invoice(invoice.vendor_id).amount_abs
    merchandise_total = ZERO
    stated_line_total = ZERO
    expected_tax_by_order: dict[str, Decimal] = defaultdict(lambda: ZERO)
    all_orders_known = True
    for line in invoice.lines:
        extension = line_extension(line)
        merchandise_total += extension
        stated_line_total += line.line_total
        order_line = order_lines.get(line.reference) if line.reference is not None else None
        tolerance = (
            policy.for_line(invoice.vendor_id, order_line.item_class).amount_abs
            if order_line is not None else default_tolerance
        )
        if abs(extension - line.line_total) > tolerance:
            findings.append(Finding(ExceptionType.RECONCILIATION, "line_total_mismatch", line.reference))
        if order_line is None or line.reference is None:
            all_orders_known = False
            continue
        order_id = line.reference.purchase_order_id
        order = orders[order_id]
        if order.currency != invoice.currency:
            all_orders_known = False
        expected_tax_by_order[order_id] += extension * order.tax_rate_pct / HUNDRED

    reconciled = merchandise_total + invoice.tax + invoice.freight
    stated = stated_line_total + invoice.tax + invoice.freight
    if max(abs(invoice.total - reconciled), abs(invoice.total - stated)) > default_tolerance:
        findings.append(Finding(ExceptionType.RECONCILIATION, "invoice_total_mismatch"))
    if all_orders_known:
        tax = sum((money(value) for value in expected_tax_by_order.values()), ZERO)
        freight_ceiling = sum((orders[key].freight_limit for key in expected_tax_by_order), ZERO)
        if abs(invoice.tax - tax) > default_tolerance:
            findings.append(Finding(ExceptionType.RECONCILIATION, "tax_differs_from_order_terms"))
        if invoice.freight - freight_ceiling > default_tolerance:
            findings.append(Finding(ExceptionType.RECONCILIATION, "freight_exceeds_order_terms"))
    return money(reconciled)


def _is_off_system_claim(note: str) -> bool:
    normalized = unicodedata.normalize("NFKC", note).casefold()
    without_formatting = "".join(character for character in normalized if unicodedata.category(character) != "Cf")
    return bool(OFF_SYSTEM_AGREEMENT.search(without_formatting))


def match(invoice: Invoice, context: MatchContext, policy: MatchingPolicy = POLICY) -> MatchResult:
    """Compare one invoice to the purchase orders, receipts, and reserved quantities as of a date."""
    if invoice.issued_on > context.as_of:
        raise ValueError("An invoice dated after the ERP snapshot cannot be matched")

    with localcontext(MATCH_PRECISION):
        findings: list[Finding] = []
        lines: list[LineEvidence] = []
        orders = _index_orders(context.orders)
        reserved, duplicate = _match_history(invoice, context.history, context.as_of)
        if duplicate:
            findings.append(Finding(ExceptionType.DUPLICATE, "possible_duplicate_invoice"))
        if context.bank_details_changed:
            findings.append(Finding(ExceptionType.BANK_DETAILS, "verified_vendor_bank_change"))
        if _is_off_system_claim(invoice.note):
            findings.append(Finding(ExceptionType.AMBIGUOUS_NOTE, "unverified_off_system_approval"))
        payment_date = context.planned_payment_on
        if (
            payment_date is not None
            and invoice.discount_window_days is not None
            and context.as_of <= payment_date
            and (payment_date - invoice.issued_on).days <= invoice.discount_window_days
        ):
            findings.append(Finding(ExceptionType.EARLY_PAYMENT, "discount_window_open_terms_pending"))

        order_lines = {
            LineKey(order.order_id, line.line_id): line
            for order in orders.values()
            if order.vendor_id == invoice.vendor_id and order.ordered_on <= context.as_of
            for line in order.lines
        }
        receipts: dict[LineKey, list[GoodsMovement]] = defaultdict(list)
        for movement in context.movements:
            if movement.posted_on <= context.as_of:
                receipts[movement.reference].append(movement)

        for key, invoice_lines in _invoice_groups(invoice.lines).items():
            if key is None:
                findings.append(Finding(ExceptionType.PURCHASE_ORDER, "purchase_order_reference_missing"))
                continue
            order_line = order_lines.get(key)
            if order_line is None:
                findings.append(Finding(ExceptionType.PURCHASE_ORDER, "purchase_order_line_unavailable", key))
                continue
            order = orders[key.purchase_order_id]
            if order.status == OrderStatus.CLOSED:
                findings.append(Finding(ExceptionType.PURCHASE_ORDER, "purchase_order_closed", key))
                continue
            evidence = _match_line(
                key, invoice_lines, order_line, receipts.get(key, []), reserved.get(key, []), order,
                invoice.currency, policy.for_line(invoice.vendor_id, order_line.item_class), findings,
            )
            if evidence is not None:
                lines.append(evidence)

        total = _match_amounts(invoice, orders, order_lines, policy, findings)
        return MatchResult(
            tuple(dict.fromkeys(findings)), tuple(lines), total, invoice.total,
            policy.auto_release_limit, bool(invoice.note.strip()),
        )
