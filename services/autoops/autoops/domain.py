"""Validated inputs for matching. Monetary values use decimal minor units."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import Enum
from types import MappingProxyType


ZERO = Decimal("0")
CENT = Decimal("0.01")
LIMIT = Decimal("1000000000000")
CURRENCIES = frozenset({"USD", "EUR", "CAD", "GBP"})
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
UNIT = re.compile(r"[A-Z][A-Z0-9]{0,7}")
MAX_LINES = 1000


def validate_identifier(value: str, name: str) -> None:
    if not isinstance(value, str) or IDENTIFIER.fullmatch(value) is None:
        raise ValueError(f"{name} must be an ASCII identifier of at most 64 characters")


def validate_unit(value: str) -> None:
    if not isinstance(value, str) or UNIT.fullmatch(value) is None:
        raise ValueError("Unit must be an uppercase ASCII unit code")


def validate_decimal(
    value: Decimal,
    name: str,
    *,
    scale: int = 6,
    positive: bool = False,
) -> None:
    if (
        not isinstance(value, Decimal)
        or not value.is_finite()
        or not ZERO <= value < LIMIT
        or (positive and value == ZERO)
    ):
        raise ValueError(f"Invalid {name}: expected a bounded decimal at scale {scale}")
    decimal_parts = value.as_tuple()
    excess_places = -int(decimal_parts.exponent) - scale
    if excess_places > 0 and any(decimal_parts.digits[-excess_places:]):
        raise ValueError(f"Invalid {name}: expected a bounded decimal at scale {scale}")


def validate_date(value: date, name: str) -> None:
    if type(value) is not date:
        raise ValueError(f"{name} must be a calendar date")


def validate_currency(value: str) -> None:
    if value not in CURRENCIES:
        raise ValueError("Unsupported two-decimal currency")


class OrderStatus(str, Enum):
    OPEN = "OPEN"
    CLOSED = "CLOSED"


class MovementKind(str, Enum):
    RECEIPT = "RECEIPT"
    RETURN = "RETURN"
    REJECTION = "REJECTION"


@dataclass(frozen=True)
class LineKey:
    purchase_order_id: str
    line_id: str

    def __post_init__(self) -> None:
        validate_identifier(self.purchase_order_id, "Purchase order ID")
        validate_identifier(self.line_id, "Purchase order line ID")


@dataclass(frozen=True)
class OrderLine:
    line_id: str
    item_class: str
    quantity: Decimal
    unit_price: Decimal
    unit: str
    uom_factors: Mapping[str, Decimal] = field(default_factory=dict)

    def __post_init__(self) -> None:
        validate_identifier(self.line_id, "Purchase order line ID")
        validate_identifier(self.item_class, "Item class")
        validate_decimal(self.quantity, "order quantity", positive=True)
        validate_decimal(self.unit_price, "order unit price")
        validate_unit(self.unit)
        factors = dict(self.uom_factors)
        for unit, factor in factors.items():
            validate_unit(unit)
            validate_decimal(factor, "unit conversion factor", positive=True)
        if self.unit in factors:
            raise ValueError("A purchase order line already defines its own unit")
        object.__setattr__(self, "uom_factors", MappingProxyType(factors))

    def factor_for(self, unit: str) -> Decimal | None:
        return Decimal(1) if unit == self.unit else self.uom_factors.get(unit)


@dataclass(frozen=True)
class PurchaseOrder:
    order_id: str
    vendor_id: str
    currency: str
    status: OrderStatus
    ordered_on: date
    delivery_due_on: date
    lines: tuple[OrderLine, ...]
    tax_rate_pct: Decimal = ZERO
    freight_limit: Decimal = ZERO

    def __post_init__(self) -> None:
        validate_identifier(self.order_id, "Purchase order ID")
        validate_identifier(self.vendor_id, "Vendor ID")
        validate_currency(self.currency)
        validate_date(self.ordered_on, "Purchase order date")
        validate_date(self.delivery_due_on, "Delivery due date")
        validate_decimal(self.tax_rate_pct, "tax rate")
        validate_decimal(self.freight_limit, "freight limit", scale=2)
        if not isinstance(self.status, OrderStatus):
            raise ValueError("Invalid purchase order status")
        if self.delivery_due_on < self.ordered_on or self.tax_rate_pct > 100:
            raise ValueError("Invalid purchase order terms")
        if not isinstance(self.lines, tuple) or not 1 <= len(self.lines) <= MAX_LINES:
            raise ValueError("Invalid number of purchase order lines")
        if len({line.line_id for line in self.lines}) != len(self.lines):
            raise ValueError("Purchase order line IDs must be unique")


@dataclass(frozen=True)
class InvoiceLine:
    reference: LineKey | None
    quantity: Decimal
    unit_price: Decimal
    unit: str
    line_total: Decimal

    def __post_init__(self) -> None:
        validate_decimal(self.quantity, "invoice quantity", positive=True)
        validate_decimal(self.unit_price, "invoice unit price")
        validate_decimal(self.line_total, "line total", scale=2)
        validate_unit(self.unit)


@dataclass(frozen=True)
class Invoice:
    invoice_id: str
    invoice_number: str
    vendor_id: str
    currency: str
    issued_on: date
    lines: tuple[InvoiceLine, ...]
    tax: Decimal
    freight: Decimal
    total: Decimal
    note: str = ""
    discount_window_days: int | None = None

    def __post_init__(self) -> None:
        validate_identifier(self.invoice_id, "Invoice ID")
        validate_identifier(self.vendor_id, "Vendor ID")
        validate_date(self.issued_on, "Invoice date")
        validate_currency(self.currency)
        if not isinstance(self.invoice_number, str) or len(self.invoice_number) > 64 or not self.invoice_number.strip():
            raise ValueError("Invalid supplier invoice number")
        if not self.invoice_number.isascii() or not self.invoice_number.isprintable():
            raise ValueError("Supplier invoice number must be printable ASCII")
        if not isinstance(self.lines, tuple) or not 1 <= len(self.lines) <= MAX_LINES:
            raise ValueError("Invalid number of invoice lines")
        if not isinstance(self.note, str) or len(self.note) > 2000:
            raise ValueError("Invoice note exceeds 2000 characters")
        if self.discount_window_days is not None and (
            type(self.discount_window_days) is not int or not 1 <= self.discount_window_days <= 365
        ):
            raise ValueError("Invalid early-payment discount window")
        validate_decimal(self.tax, "invoice tax", scale=2)
        validate_decimal(self.freight, "invoice freight", scale=2)
        validate_decimal(self.total, "invoice total", scale=2)


@dataclass(frozen=True)
class GoodsMovement:
    reference: LineKey
    quantity: Decimal
    unit: str
    kind: MovementKind
    posted_on: date

    def __post_init__(self) -> None:
        validate_decimal(self.quantity, "goods movement quantity", positive=True)
        validate_unit(self.unit)
        validate_date(self.posted_on, "Goods movement date")
        if not isinstance(self.kind, MovementKind):
            raise ValueError("Invalid goods movement kind")


@dataclass(frozen=True)
class PriorInvoice:
    invoice: Invoice
    reserved_lines: tuple[InvoiceLine, ...] = ()


@dataclass(frozen=True)
class MatchContext:
    as_of: date
    orders: tuple[PurchaseOrder, ...] = ()
    movements: tuple[GoodsMovement, ...] = ()
    history: tuple[PriorInvoice, ...] = ()
    bank_details_changed: bool = False
    planned_payment_on: date | None = None

    def __post_init__(self) -> None:
        validate_date(self.as_of, "Match date")
        if self.planned_payment_on is not None:
            validate_date(self.planned_payment_on, "Planned payment date")
        if type(self.bank_details_changed) is not bool:
            raise ValueError("Bank details change flag must come from the trusted case context")


@dataclass(frozen=True)
class Tolerances:
    price_pct: Decimal = Decimal("2")
    quantity_over_pct: Decimal = ZERO
    amount_abs: Decimal = Decimal("0.01")

    def __post_init__(self) -> None:
        validate_decimal(self.price_pct, "unit price tolerance")
        validate_decimal(self.quantity_over_pct, "quantity tolerance")
        validate_decimal(self.amount_abs, "money reconciliation tolerance", scale=2)
        if self.price_pct > 100 or self.quantity_over_pct > 100:
            raise ValueError("Percentage tolerances cannot exceed 100")


@dataclass(frozen=True)
class MatchingPolicy:
    defaults: Tolerances = Tolerances()
    by_vendor: Mapping[str, Tolerances] = field(default_factory=dict)
    by_item_class: Mapping[str, Tolerances] = field(default_factory=dict)
    auto_release_limit: Decimal = Decimal("10000.00")

    def __post_init__(self) -> None:
        validate_decimal(self.auto_release_limit, "automatic release limit", scale=2)
        for attr in ("by_vendor", "by_item_class"):
            overrides = dict(getattr(self, attr))
            for key, value in overrides.items():
                validate_identifier(key, attr)
                if not isinstance(value, Tolerances):
                    raise ValueError(f"{attr} must contain validated tolerances")
            object.__setattr__(self, attr, MappingProxyType(overrides))

    def for_line(self, vendor_id: str, item_class: str) -> Tolerances:
        return self.by_vendor.get(vendor_id, self.by_item_class.get(item_class, self.defaults))

    def for_invoice(self, vendor_id: str) -> Tolerances:
        return self.by_vendor.get(vendor_id, self.defaults)
