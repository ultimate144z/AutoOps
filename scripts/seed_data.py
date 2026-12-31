"""Generate deterministic, synthetic ERP inputs for local testing and demos."""

from __future__ import annotations

import argparse
import json
import random
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
MUTATIONS = (
    ("clean", []),
    ("price_variance", ["E01"]),
    ("missing_receipt", ["E04"]),
    ("partial_delivery", ["E02", "E05", "E16"]),
)


def goods_receipt(po_id: str, item_id: str, sequence: int, quantity: int) -> str:
    root = ET.Element("WMMBID02")
    idoc = ET.SubElement(root, "IDOC", BEGIN="1")
    control = ET.SubElement(idoc, "EDI_DC40", SEGMENT="1")
    for name, value in (("DOCNUM", f"SYN-{sequence:04d}"), ("IDOCTYP", "WMMBID02"), ("MESTYP", "WMMBXY")):
        ET.SubElement(control, name).text = value
    header = ET.SubElement(idoc, "E1MBXYH", SEGMENT="1")
    ET.SubElement(header, "BUDAT").text = "20260201"
    item = ET.SubElement(idoc, "E1MBXYI", SEGMENT="1")
    for name, value in (("MATNR", item_id), ("BWART", "101"), ("MENGE", str(quantity)),
                        ("MEINS", "EA"), ("EBELN", po_id), ("EBELP", "0010")):
        ET.SubElement(item, name).text = value
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="unicode") + "\n"


def generate(seed: int, requested: int) -> tuple[list[dict], list[dict]]:
    rng = random.Random(seed)
    records, expected = [], []
    for sequence in range(1, requested + 1):
        mutation, exceptions = MUTATIONS[(sequence - 1) % len(MUTATIONS)]
        suffix = f"{sequence:04d}"
        po_id, item_id, invoice_id = f"PO-SYN-{suffix}", f"MAT-SYN-{suffix}", f"INV-SYN-{suffix}"
        vendor = f"V-SYN-{1 + ((sequence - 1) % 15):02d}"
        price, quantity = rng.randint(10, 35), rng.randint(20, 200)
        billed_price = price + 2 if mutation == "price_variance" else price
        receipt_qty = quantity // 2 if mutation == "partial_delivery" else quantity
        order = {
            "id": po_id, "vendorId": vendor, "currency": "USD", "status": "OPEN",
            "orderedOn": "2026-01-10", "deliveryDueOn": "2026-02-01", "taxRatePct": 0, "freightLimit": 0,
            "lines": [{"lineId": "0010", "itemId": item_id, "itemClass": "FASTENERS",
                       "quantity": quantity, "unitPrice": price, "unit": "EA"}],
        }
        invoice = {
            "id": invoice_id, "invoiceNumber": f"SYN-AP-{suffix}", "vendorId": vendor, "currency": "USD",
            "issuedOn": "2026-02-03", "tax": 0, "freight": 0, "total": quantity * billed_price,
            "lines": [{"purchaseOrderId": po_id, "purchaseOrderLineId": "0010", "quantity": quantity,
                       "unitPrice": billed_price, "unit": "EA", "lineTotal": quantity * billed_price}],
        }
        records.append({
            "purchase_order": order, "invoice": invoice,
            "goods_receipt_xml": (
                None if mutation == "missing_receipt" else goods_receipt(po_id, item_id, sequence, receipt_qty)
            ),
        })
        expected.append({"invoice_id": invoice_id, "mutation": mutation, "exception_types": exceptions})
    return records, expected


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=20261230)
    parser.add_argument("--cases", type=int, default=24)
    args = parser.parse_args()
    if not 0 <= args.seed <= 2**32 - 1 or not 1 <= args.cases <= 500:
        parser.error("seed must be an unsigned 32-bit integer and cases must be between 1 and 500")
    inputs, labels = generate(args.seed, args.cases)
    output = ROOT / "data/generated" / f"seed-{args.seed}-{args.cases}"
    contents = {
        name: (json.dumps({"seed": args.seed, "records": rows}, indent=2) + "\n").encode("utf-8")
        for name, rows in (("erp-inputs.json", inputs), ("expected.json", labels))
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    if not output.exists():
        with tempfile.TemporaryDirectory(dir=output.parent) as scratch:
            staging = Path(scratch) / "dataset"
            staging.mkdir()
            for filename, data in contents.items():
                (staging / filename).write_bytes(data)
            try:
                staging.rename(output)
            except OSError:
                if not output.is_dir():
                    raise
    if any(not (output / name).is_file() or (output / name).read_bytes() != data for name, data in contents.items()):
        parser.error(f"existing dataset differs from generated data at {output}")
    print(output)


if __name__ == "__main__":
    main()
