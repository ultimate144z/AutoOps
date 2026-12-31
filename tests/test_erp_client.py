import json
import unittest
from datetime import date
from decimal import Decimal

from services.autoops.autoops.erp_client import ErpProtocolError, ErpReadClient, parse_snapshot
from services.autoops.autoops.matcher import match


def fixture() -> dict:
    return {
        "ledgerVersion": 5,
        "invoice": {
            "status": "PENDING", "version": 1,
            "document": {
                "id": "INV-1", "vendorId": "V-1", "invoiceNumber": "AP-1", "currency": "USD",
                "issuedOn": "2026-02-05", "tax": 0, "freight": 0, "total": 1000.00,
                "lines": [{
                    "purchaseOrderId": "PO-1", "purchaseOrderLineId": "0010", "unit": "EA",
                    "quantity": 100, "unitPrice": 10.00, "lineTotal": 1000.00,
                }],
            },
        },
        "orders": [{
            "id": "PO-1", "vendorId": "V-1", "currency": "USD", "status": "OPEN",
            "orderedOn": "2026-02-01", "deliveryDueOn": "2026-02-04", "taxRatePct": 0, "freightLimit": 0,
            "lines": [{"lineId": "0010", "itemClass": "PARTS", "quantity": 100,
                       "unitPrice": 10.00, "unit": "EA", "unitFactors": None}],
        }],
        "receipts": [{
            "documentNumber": "DOC-1", "postedOn": "2026-02-04",
            "items": [{"purchaseOrderId": "PO-1", "purchaseOrderLineId": "0010", "quantity": 100,
                       "unit": "EA", "movement": "RECEIPT"}],
        }],
        "history": [],
    }


class ErpClientTests(unittest.TestCase):
    def test_typed_snapshot_feeds_matcher(self):
        snapshot = parse_snapshot(json.dumps(fixture()).encode(), "INV-1", date(2026, 2, 5))
        result = match(snapshot.invoice, snapshot.context)
        self.assertEqual(snapshot.ledger_version, 5)
        self.assertEqual(snapshot.invoice.total, Decimal("1000.00"))
        self.assertTrue(result.auto_release)

    def test_response_for_another_invoice_is_rejected(self):
        with self.assertRaises(ErpProtocolError):
            parse_snapshot(json.dumps(fixture()).encode(), "INV-2", date(2026, 2, 5))

    def test_foreign_vendor_and_receipts_are_rejected(self):
        for invalid in ("vendor", "receipt"):
            payload = fixture()
            if invalid == "vendor":
                payload["orders"][0]["vendorId"] = "V-888"
            else:
                payload["receipts"][0]["items"][0]["purchaseOrderId"] = "PO-888"
            with self.subTest(invalid=invalid), self.assertRaises(ErpProtocolError):
                parse_snapshot(json.dumps(payload).encode(), "INV-1", date(2026, 2, 5))

    def test_decimal_text_boolean_and_duplicate_fields_are_rejected(self):
        valid = json.dumps(fixture()).encode()
        for raw in (
            valid.replace(b'"total": 1000.0', b'"total": "1000.0"'),
            valid.replace(b'"ledgerVersion": 5', b'"ledgerVersion": true'),
            valid.replace(b'"ledgerVersion": 5', b'"ledgerVersion": 4, "ledgerVersion": 5'),
        ):
            with self.subTest(raw=raw[:25]), self.assertRaises(ErpProtocolError):
                parse_snapshot(raw, "INV-1", date(2026, 2, 5))

    def test_rejects_cleartext_remote_origin_and_credentials_in_url(self):
        for url in ("http://192.0.2.1", "http://user:pass@127.0.0.1", "http://127.0.0.1/api", "ftp://erp-sim"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                ErpReadClient(url, "a" * 64)
