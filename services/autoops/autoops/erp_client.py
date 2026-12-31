"""Read-only HTTP client for the ERP matching snapshot contract."""

from __future__ import annotations

import http.client
import json
import re
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from urllib.parse import urlsplit

from .domain import (
    GoodsMovement, Invoice, InvoiceLine, LineKey, MatchContext, MovementKind, OrderLine, OrderStatus,
    PriorInvoice, PurchaseOrder, validate_identifier,
)


MAX_SNAPSHOT_BYTES = 4 * 1024 * 1024
SERVICE_TOKEN = re.compile(r"[0-9a-f]{64}")
RESERVATION_STATUSES = frozenset({"RELEASED", "SHORT_PAID"})
INVOICE_STATUSES = RESERVATION_STATUSES | {"PENDING", "HELD", "REJECTED", "CREDIT_REQUESTED"}
LOCAL_ERP_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "erp-sim"})


class ErpProtocolError(RuntimeError):
    """The ERP response could not be used to build a trustworthy matching snapshot."""


@dataclass(frozen=True)
class ErpMatchSnapshot:
    ledger_version: int
    invoice_version: int
    invoice_status: str
    invoice: Invoice
    context: MatchContext


def _bounded_number(value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise ValueError("ERP monetary and quantity fields must be JSON numbers")
    return Decimal(value)


def _version(value: object) -> int:
    if type(value) is not int or not 1 <= value < 2**63:
        raise ValueError("Invalid ERP version")
    return value


def _list(value: object, limit: int) -> list:
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError("Invalid number of ERP objects")
    return value


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result: dict = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate ERP response field")
        result[key] = value
    return result


def _invoice_line(item: dict) -> InvoiceLine:
    po_id = item["purchaseOrderId"]
    line_id = item["purchaseOrderLineId"]
    reference = None if po_id is None and line_id is None else LineKey(po_id, line_id)
    return InvoiceLine(reference, _bounded_number(item["quantity"]), _bounded_number(item["unitPrice"]),
                       item["unit"], _bounded_number(item["lineTotal"]))


def _invoice(view: dict) -> tuple[Invoice, str]:
    document = view["document"]
    status = view["status"]
    if status not in INVOICE_STATUSES:
        raise ValueError("Unknown invoice state")
    note = document.get("note")
    return Invoice(
        document["id"], document["invoiceNumber"], document["vendorId"], document["currency"],
        date.fromisoformat(document["issuedOn"]),
        tuple(_invoice_line(row) for row in _list(document["lines"], 1000)),
        _bounded_number(document["tax"]), _bounded_number(document["freight"]), _bounded_number(document["total"]),
        "" if note is None else note, document.get("discountWindowDays"),
    ), status


def _order_line(item: dict) -> OrderLine:
    factors = item.get("unitFactors")
    if factors is None:
        factors = {}
    if not isinstance(factors, dict) or len(factors) > 20:
        raise ValueError("Invalid unit conversions")
    return OrderLine(
        item["lineId"], item["itemClass"], _bounded_number(item["quantity"]),
        _bounded_number(item["unitPrice"]), item["unit"], {key: _bounded_number(value) for key, value in factors.items()},
    )


def _order(document: dict) -> PurchaseOrder:
    return PurchaseOrder(
        document["id"], document["vendorId"], document["currency"], OrderStatus(document["status"]),
        date.fromisoformat(document["orderedOn"]), date.fromisoformat(document["deliveryDueOn"]),
        tuple(_order_line(row) for row in _list(document["lines"], 1000)),
        _bounded_number(document["taxRatePct"]), _bounded_number(document["freightLimit"]),
    )


def _receipt_items(receipt: dict) -> list[GoodsMovement]:
    posted_on = date.fromisoformat(receipt["postedOn"])
    return [
        GoodsMovement(LineKey(item["purchaseOrderId"], item["purchaseOrderLineId"]),
                      _bounded_number(item["quantity"]), item["unit"], MovementKind(item["movement"]), posted_on)
        for item in _list(receipt["items"], 500)
    ]


def parse_snapshot(raw: bytes, invoice_id: str, as_of: date) -> ErpMatchSnapshot:
    if len(raw) > MAX_SNAPSHOT_BYTES:
        raise ErpProtocolError("ERP snapshot exceeds the size limit")
    try:
        payload = json.loads(raw, parse_float=Decimal, object_pairs_hook=_unique_object)
        view = payload["invoice"]
        invoice, status = _invoice(view)
        if invoice.invoice_id != invoice_id:
            raise ValueError("ERP returned a different invoice")

        orders = tuple(_order(row) for row in _list(payload["orders"], 1000))
        referred_order_ids = {line.reference.purchase_order_id for line in invoice.lines if line.reference is not None}
        if any(po.vendor_id != invoice.vendor_id or po.order_id not in referred_order_ids for po in orders):
            raise ValueError("ERP returned a purchase order outside the invoice scope")
        owned_orders = {po.order_id for po in orders}
        movements = tuple(
            movement for receipt in _list(payload["receipts"], 1000) for movement in _receipt_items(receipt)
        )
        if any(movement.reference.purchase_order_id not in owned_orders for movement in movements):
            raise ValueError("ERP returned a goods receipt outside the invoice scope")

        history = []
        for entry in _list(payload["history"], 1000):
            older, older_status = _invoice(entry)
            if older.vendor_id != invoice.vendor_id or older.invoice_id == invoice_id:
                raise ValueError("ERP returned invalid invoice history")
            reservations = (
                tuple(line for line in older.lines if line.reference is not None)
                if older_status in RESERVATION_STATUSES else ()
            )
            history.append(PriorInvoice(older, reservations))
        return ErpMatchSnapshot(
            _version(payload["ledgerVersion"]), _version(view["version"]), status, invoice,
            MatchContext(as_of, orders, movements, tuple(history)),
        )
    except (KeyError, TypeError, ValueError, ArithmeticError, RecursionError):
        raise ErpProtocolError("ERP returned an invalid matching snapshot") from None


def _erp_origin(base_url: str) -> tuple[type, str, int | None]:
    url = urlsplit(base_url)
    if (
        url.scheme not in {"http", "https"} or not url.hostname or url.username is not None
        or url.password is not None or url.path not in ("", "/") or url.query or url.fragment
        or (url.scheme == "http" and url.hostname not in LOCAL_ERP_HOSTS)
    ):
        raise ValueError("Configure an HTTPS ERP origin or an explicitly supported local HTTP origin")
    connection = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    return connection, url.hostname, url.port


class ErpReadClient:
    def __init__(self, base_url: str, read_token: str, timeout: float = 5.0):
        self._connection, self._host, self._port = _erp_origin(base_url)
        if SERVICE_TOKEN.fullmatch(read_token) is None:
            raise ValueError("ERP read credentials must be 32-byte lowercase hex tokens")
        if not 0 < timeout <= 60:
            raise ValueError("ERP timeout must be between zero and 60 seconds")
        self._read_token = read_token
        self._timeout = timeout

    def snapshot(self, invoice_id: str, as_of: date) -> ErpMatchSnapshot:
        validate_identifier(invoice_id, "Invoice ID")
        try:
            with closing(self._connection(self._host, self._port, timeout=self._timeout)) as connection:
                connection.request(
                    "GET", f"/api/v1/invoices/{invoice_id}/match-snapshot",
                    headers={"Authorization": f"Bearer {self._read_token}", "Accept": "application/json"},
                )
                response = connection.getresponse()
                if response.status != 200:
                    raise ErpProtocolError(f"ERP snapshot request returned HTTP {response.status}")
                content_type = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
                if content_type != "application/json":
                    raise ErpProtocolError("ERP snapshot did not return JSON")
                raw = response.read(MAX_SNAPSHOT_BYTES + 1)
        except (OSError, http.client.HTTPException):
            raise ErpProtocolError("ERP snapshot service is unavailable") from None
        return parse_snapshot(raw, invoice_id, as_of)
