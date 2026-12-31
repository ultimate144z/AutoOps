"""Deterministic settlement calculations for the supported synthetic contract terms."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, localcontext

from .domain import MovementKind
from .erp_client import ErpMatchSnapshot
from .late_terms import LateCreditTerms, TermReading, read_patterns, read_template, resolve_reading
from .matcher import MATCH_PRECISION, ExceptionType, match, money
from .policy_store import PolicyHit, PolicySearch
from .review_policy import Action, ComputedAmount


LATE_SECTION = " §5.1"


@dataclass(frozen=True)
class LateDelivery:
    """A fully received late invoice line and the one effective clause that governs it."""

    clause: PolicyHit
    days_late: int
    last_days_late: int


def late_delivery(snapshot: ErpMatchSnapshot, evidence: PolicySearch | None) -> LateDelivery | None:
    """Return the late delivery when the credit calculation can apply to this invoice."""
    invoice = snapshot.invoice
    if (evidence is None or evidence.quarantined_clause_ids or invoice.currency != "USD" or len(invoice.lines) != 1
            or invoice.tax or invoice.freight or invoice.total <= 0 or invoice.vendor_id != evidence.vendor_id
            or snapshot.context.as_of != evidence.as_of):
        return None
    if match(invoice, snapshot.context).exception_types != (ExceptionType.LATE_DELIVERY,):
        return None
    clauses = [hit for hit in evidence.hits if hit.clause_id.endswith(LATE_SECTION)]
    line = invoice.lines[0]
    if len(clauses) != 1 or line.reference is None:
        return None
    order = next((value for value in snapshot.context.orders if value.order_id == line.reference.purchase_order_id), None)
    if order is None:
        return None
    movements = tuple(move for move in snapshot.context.movements
                      if move.reference == line.reference and move.posted_on <= snapshot.context.as_of)
    if not movements or any(move.kind != MovementKind.RECEIPT or move.unit != line.unit for move in movements):
        return None
    with localcontext(MATCH_PRECISION):
        if sum((move.quantity for move in movements), Decimal(0)) != line.quantity:
            return None
    # The credit applies to late goods. The earliest receipt decides whether every unit on the line was late enough.
    delays = [(move.posted_on - order.delivery_due_on).days for move in movements]
    return LateDelivery(clauses[0], min(delays), max(delays))


def clause_terms(clause: PolicyHit, reading: Mapping | None = None) -> tuple[LateCreditTerms | None, str]:
    """Return the terms in a clause and which readers support them.

    A stored model reading counts only for the document and clause it was taken from. When the fixed patterns and the
    model's quotes lead to different terms, there are no terms and the case goes to a person.
    """
    terms = read_template(clause.text) or read_patterns(clause.text)
    if reading is None or (reading["clause_id"], reading["document_sha256"]) != (clause.clause_id, clause.document_sha256):
        return terms, "patterns"
    quoted = resolve_reading(clause.text, TermReading(reading["days_quote"], reading["percent_quote"]))
    if terms is None:
        return quoted, "model"
    return (terms if quoted in (None, terms) else None), "patterns_and_model"


def late_delivery_amounts(snapshot: ErpMatchSnapshot, evidence: PolicySearch | None,
                          reading: Mapping | None = None) -> dict[str, tuple[ComputedAmount, str]]:
    delivery = late_delivery(snapshot, evidence)
    terms = None if delivery is None else clause_terms(delivery.clause, reading)[0]
    if delivery is None or terms is None or delivery.days_late <= terms.grace_days:
        return {}
    invoice = snapshot.invoice
    with localcontext(MATCH_PRECISION):
        credit = money(invoice.total * terms.credit_pct / 100)
    if not 0 < credit < invoice.total:
        return {}
    common = (invoice.currency, invoice.invoice_id, snapshot.ledger_version, snapshot.invoice_version, snapshot.context.as_of)
    return {"late_payment": (ComputedAmount(Action.SHORT_PAY, invoice.total - credit, *common), delivery.clause.clause_id),
            "late_credit": (ComputedAmount(Action.CREDIT_MEMO, credit, *common), delivery.clause.clause_id)}


def approved_amounts(snapshot: ErpMatchSnapshot, evidence: PolicySearch | None, citations: tuple[str, ...],
                     reading: Mapping | None = None) -> dict[str, ComputedAmount]:
    return {key: value for key, (value, clause) in late_delivery_amounts(snapshot, evidence, reading).items()
            if clause in citations}
