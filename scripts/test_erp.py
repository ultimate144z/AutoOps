"""Test the real ERP HTTP API against a disposable Postgres Compose project."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import http.client
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ASSEMBLY = ROOT / "services/erp-sim/bin/Release/net10.0/ErpSim.dll"
LISTENING = re.compile(r"Now listening on: http://127\.0\.0\.1:(\d+)")
SERVER: ErpServer


class ErpServer:
    def __init__(self, dotnet: str, directory: Path, postgres_bin: Path | None = None):
        self.dotnet = dotnet
        self.directory = directory
        self.compose = [
            "docker", "compose", "-f", str(ROOT / "deploy/compose.erp.yaml"),
            "--project-name", "autoops-test-" + secrets.token_hex(6),
        ]
        self.read_token = secrets.token_hex(32)
        self.ingest_token = secrets.token_hex(32)
        self.execute_token = secrets.token_hex(32)
        self.environment = {
            **os.environ,
            "AUTOOPS_MIGRATION_DB_PASSWORD": secrets.token_hex(32),
            "AUTOOPS_ERP_DB_PASSWORD": secrets.token_hex(32),
            "AUTOOPS_ERP_DB_PORT": "0",
            "Erp__ReadToken": self.read_token,
            "Erp__IngestToken": self.ingest_token,
            "Erp__ExecuteToken": self.execute_token,
            "ASPNETCORE_URLS": "http://127.0.0.1:0",
            "ASPNETCORE_ENVIRONMENT": "Production",
        }
        self.process: subprocess.Popen | None = None
        self.port: int | None = None
        self.postgres_bin = postgres_bin
        self.data_directory = directory / "postgres"

    def run_compose(self, *arguments: str, timeout: int = 90) -> str:
        log_path = self.directory / f"compose-{arguments[0]}.log"
        with log_path.open("wb") as log:
            result = subprocess.run(
                [*self.compose, *arguments], cwd=ROOT, env=self.environment, check=False,
                stdout=log, stderr=subprocess.STDOUT, timeout=timeout,
            )
        output = log_path.read_text(encoding="utf-8", errors="replace")
        if result.returncode:
            raise RuntimeError(f"Docker Compose {arguments[0]} failed: {self.redact(output)[-3000:]}")
        return output

    def run_native(self, program: str, *arguments: str) -> None:
        assert self.postgres_bin is not None
        binary = self.postgres_bin / (program + (".exe" if os.name == "nt" else ""))
        log_path = self.directory / f"postgres-{program}.log"
        with log_path.open("ab") as log:
            result = subprocess.run(
                [str(binary), *arguments], cwd=ROOT, env=self.environment, check=False,
                stdout=log, stderr=subprocess.STDOUT, timeout=45,
            )
        if result.returncode:
            details = log_path.read_text(encoding="utf-8", errors="replace")
            server_log = self.directory / "postgres-server.log"
            if program == "pg_ctl" and server_log.is_file():
                details += server_log.read_text(encoding="utf-8", errors="replace")
            raise RuntimeError(f"Native PostgreSQL command {program} failed.\n{self.redact(details)[-2500:]}")

    def start_native(self) -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            db_port = listener.getsockname()[1]
        password = self.directory / "initdb-password"
        password.write_text(self.environment["AUTOOPS_MIGRATION_DB_PASSWORD"] + "\n", encoding="ascii")
        try:
            self.run_native(
                "initdb", "-D", str(self.data_directory), "--no-locale", "--encoding=UTF8",
                "--username=autoops_migrator", "--auth=scram-sha-256", f"--pwfile={password}",
            )
        finally:
            password.unlink()
        self.run_native(
            "pg_ctl", "start", "-D", str(self.data_directory), "-w", "-t", "25",
            "-l", str(self.directory / "postgres-server.log"),
            # Ubuntu's build puts a Unix socket in a system folder that other accounts cannot write to. Only TCP is used.
            "-o", f"-h 127.0.0.1 -p {db_port} -c unix_socket_directories= -c shared_buffers=24MB -c max_connections=20",
        )
        self.environment.update({
            "PGHOST": "127.0.0.1", "PGPORT": str(db_port), "PGUSER": "autoops_migrator",
            "PGPASSWORD": self.environment["AUTOOPS_MIGRATION_DB_PASSWORD"],
        })
        try:
            self.run_native("createdb", "autoops")
            self.run_native("psql", "--no-psqlrc", "--dbname=autoops", "--file", str(ROOT / "deploy/db/001-erp.sql"))
        finally:
            self.environment.pop("PGPASSWORD")
        return db_port

    def start(self) -> None:
        if self.postgres_bin is None:
            self.run_compose("up", "--detach", "--wait", "--wait-timeout", "60", timeout=100)
            match = re.search(r"^127\.0\.0\.1:(\d+)\s*$", self.run_compose("port", "postgres", "5432"), re.MULTILINE)
            if match is None:
                raise RuntimeError("Expected a loopback-only PostgreSQL port")
            db_port = int(match[1])
        else:
            db_port = self.start_native()
        self.environment["ConnectionStrings__Erp"] = (
            f"Host=127.0.0.1;Port={db_port};Database=autoops;Username=autoops_erp;"
            f"Password={self.environment['AUTOOPS_ERP_DB_PASSWORD']};SSL Mode=Disable;Timeout=5;Command Timeout=10"
        )
        self.start_api()

    def start_api(self, *, check_database: bool = True) -> None:
        log_path = self.directory / "erp.log"
        with log_path.open("wb") as log:
            self.process = subprocess.Popen(
                [self.dotnet, str(ASSEMBLY)], cwd=ROOT, env=self.environment,
                stdout=log, stderr=subprocess.STDOUT,
            )
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            lines = log_path.read_text(encoding="utf-8", errors="replace")
            listening = LISTENING.search(lines)
            if listening is not None:
                self.port = int(listening[1])
                if self.request("GET", "/readyz" if check_database else "/healthz")[0] == 200:
                    return
            if self.process.poll() is not None:
                break
            time.sleep(0.15)
        details = self.redact(log_path.read_text(encoding="utf-8", errors="replace"))
        raise RuntimeError(f"ERP did not become ready.\n{details[-3500:]}")

    def redact(self, text: str) -> str:
        for key, secret in self.environment.items():
            if secret and ((key.startswith("AUTOOPS_") and key.endswith("_DB_PASSWORD"))
                           or key in {"Erp__ReadToken", "Erp__IngestToken", "Erp__ExecuteToken"}):
                text = text.replace(secret, "[redacted]")
        return text

    def stop_api(self) -> None:
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        self.port = None

    def close(self) -> None:
        self.stop_api()
        if self.postgres_bin is None:
            self.run_compose("down", "--volumes", "--timeout", "5", timeout=45)
        elif (self.data_directory / "postmaster.pid").is_file():
            self.run_native("pg_ctl", "stop", "-D", str(self.data_directory), "-m", "fast", "-w", "-t", "25")

    def request(self, method: str, path: str, value=None, *, token=None, headers=None, body=None):
        if self.port is None:
            raise RuntimeError("ERP API is not listening")
        request_headers = dict(headers or {})
        if token is not None:
            request_headers["Authorization"] = f"Bearer {token}"
        if value is not None:
            body = json.dumps(value).encode("utf-8")
            request_headers["Content-Type"] = "application/json"
        with contextlib.closing(http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)) as connection:
            connection.request(method, path, body=body, headers=request_headers)
            response = connection.getresponse()
            content = response.read(2 * 1024 * 1024 + 1)
            if len(content) > 2 * 1024 * 1024:
                raise RuntimeError("ERP emitted an oversized test response")
            return response.status, json.loads(content) if content else None


def order(ident: str) -> dict:
    return {
        "id": ident, "vendorId": "V-TEST", "currency": "USD", "status": "OPEN",
        "orderedOn": "2026-01-10", "deliveryDueOn": "2026-02-01", "taxRatePct": 0,
        "freightLimit": 0, "lines": [{
            "lineId": "0010", "itemId": "ITEM-TEST", "itemClass": "FASTENERS",
            "quantity": 100, "unitPrice": 10, "unit": "EA",
        }],
    }


def invoice(ident: str, order_id: str) -> dict:
    return {
        "id": ident, "invoiceNumber": ident, "vendorId": "V-TEST", "currency": "USD",
        "issuedOn": "2026-02-02", "tax": 0, "freight": 0, "total": 1000,
        "lines": [{"purchaseOrderId": order_id, "purchaseOrderLineId": "0010",
                   "quantity": 100, "unitPrice": 10, "unit": "EA", "lineTotal": 1000}],
    }


def receipt(order_id: str, number: str) -> bytes:
    return f"""<WMMBID02>
  <IDOC BEGIN="1">
    <EDI_DC40 SEGMENT="1"><DOCNUM>{number}</DOCNUM><IDOCTYP>WMMBID02</IDOCTYP><MESTYP>WMMBXY</MESTYP></EDI_DC40>
    <E1MBXYH SEGMENT="1"><BUDAT>20260201</BUDAT></E1MBXYH>
    <E1MBXYI SEGMENT="1"><MATNR>ITEM-TEST</MATNR><BWART>101</BWART><MENGE>100</MENGE><MEINS>EA</MEINS>
      <EBELN>{order_id}</EBELN><EBELP>0010</EBELP></E1MBXYI>
  </IDOC>
</WMMBID02>""".encode()


class ErpIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.ref = secrets.token_hex(6)
        self.po = "PO-" + self.ref
        self.invoice = "INV-" + self.ref
        self.request = SERVER.request

    def add_documents(self):
        self.assertEqual(self.request("POST", "/api/v1/purchase-orders", order(self.po), token=SERVER.ingest_token)[0], 201)
        self.assertEqual(self.request("POST", "/api/v1/invoices", invoice(self.invoice, self.po), token=SERVER.ingest_token)[0], 201)
        self.assertEqual(self.post_xml(receipt(self.po, self.ref))[0], 202)

    def post_xml(self, xml: bytes):
        return self.request("POST", "/api/v1/idoc/goods-receipts", body=xml,
                            headers={"Content-Type": "application/xml"}, token=SERVER.ingest_token)

    def snapshot(self, invoice_id: str | None = None) -> dict:
        target = invoice_id or self.invoice
        status, snapshot = self.request("GET", f"/api/v1/invoices/{target}/match-snapshot", token=SERVER.read_token)
        self.assertEqual(status, 200)
        return snapshot

    def action(self, snapshot: dict, key: str, *, token: str | None, amount=1000, invoice_id: str | None = None):
        value = {
            "expectedInvoiceVersion": snapshot["invoice"]["version"],
            "expectedLedgerVersion": snapshot["ledgerVersion"],
            "amount": amount, "approverId": "TEST-APPROVER",
            "approverRole": "AP_MANAGER", "reasonCode": "INTEGRATION_CASE",
        }
        return self.request(
            "POST", f"/api/v1/invoices/{invoice_id or self.invoice}/actions/release", value,
            headers={"Idempotency-Key": key}, token=token,
        )

    def test_openapi_describes_routes_and_idempotency_header(self):
        status, contract = self.request("GET", "/openapi/v1.json")
        self.assertEqual(status, 200)
        self.assertIn("/api/v1/invoices/{id}/match-snapshot", contract["paths"])
        self.assertIn("Idempotency-Key", {field["name"] for field in
            contract["paths"]["/api/v1/invoices/{id}/actions/{action}"]["post"]["parameters"]})

    def test_matching_snapshot_returns_purchase_receipt_and_invoice(self):
        self.add_documents()
        snapshot = self.snapshot()
        self.assertEqual(snapshot["orders"][0]["id"], self.po)
        self.assertEqual(snapshot["receipts"][0]["items"][0]["quantity"], 100)
        self.assertEqual(snapshot["invoice"]["document"]["total"], 1000)

    def test_live_python_client_reads_exact_match_snapshot(self):
        self.add_documents()
        sys.path.insert(0, str(ROOT))
        try:
            from services.autoops.autoops.erp_client import ErpReadClient
            from services.autoops.autoops.matcher import match

            client = ErpReadClient(f"http://127.0.0.1:{SERVER.port}", SERVER.read_token)
            snapshot = client.snapshot(self.invoice, date(2026, 2, 3))
            result = match(snapshot.invoice, snapshot.context)
            self.assertTrue(result.auto_release)
            self.assertEqual(result.lines[0].available_quantity, 100)
            self.assertEqual(result.reconciled_total, 1000)
        finally:
            sys.path.remove(str(ROOT))

    def test_credentials_are_bound_to_action_scope(self):
        self.add_documents()
        snapshot = self.snapshot()
        key = hashlib.sha256(self.ref.encode()).hexdigest()
        for token, expected in ((None, 401), (SERVER.read_token, 403), (SERVER.ingest_token, 403)):
            with self.subTest(status=expected):
                self.assertEqual(self.action(snapshot, key, token=token)[0], expected)
        after = self.snapshot()
        self.assertEqual(after["invoice"]["status"], "PENDING")
        self.assertEqual(after["ledgerVersion"], snapshot["ledgerVersion"])

    def test_action_authentication_runs_before_database_access(self):
        snapshot = {"invoice": {"version": 1}, "ledgerVersion": 1}
        key = hashlib.sha256(self.ref.encode()).hexdigest()
        for token, expected in ((None, 401), (SERVER.read_token, 403), (SERVER.ingest_token, 403)):
            with self.subTest(status=expected):
                self.assertEqual(self.action(snapshot, key, token=token)[0], expected)

    def test_idempotent_replay_and_readback_after_api_restart(self):
        self.add_documents()
        snapshot = self.snapshot()
        key = hashlib.sha256(self.ref.encode()).hexdigest()
        status, first = self.action(snapshot, key, token=SERVER.execute_token)
        self.assertEqual(status, 200)
        SERVER.stop_api()
        SERVER.start_api()
        self.assertEqual(self.action(snapshot, key, token=SERVER.execute_token), (200, first))
        self.assertEqual(self.action(snapshot, key, token=SERVER.execute_token, amount=999)[0], 409)
        self.assertEqual(self.request("GET", "/api/v1/actions/" + first["id"], token=SERVER.execute_token), (200, first))
        after = self.snapshot()
        self.assertEqual(after["ledgerVersion"], snapshot["ledgerVersion"] + 1)
        self.assertEqual(after["invoice"]["version"], snapshot["invoice"]["version"] + 1)

    def test_simultaneous_replay_creates_one_action(self):
        self.add_documents()
        snapshot = self.snapshot()
        key = hashlib.sha256(self.ref.encode()).hexdigest()
        with ThreadPoolExecutor(max_workers=4) as workers:
            pending = [workers.submit(self.action, snapshot, key, token=SERVER.execute_token) for _ in range(4)]
            results = [future.result() for future in pending]
        self.assertEqual({status for status, _ in results}, {200})
        self.assertEqual(len({body["id"] for _, body in results}), 1)
        self.assertEqual(self.snapshot()["ledgerVersion"], snapshot["ledgerVersion"] + 1)

    def test_competing_invoices_cannot_use_the_same_approval_snapshot(self):
        self.add_documents()
        other = self.invoice + "-2"
        self.assertEqual(self.request("POST", "/api/v1/invoices", invoice(other, self.po), token=SERVER.ingest_token)[0], 201)
        snapshots = {ident: self.snapshot(ident) for ident in (self.invoice, other)}
        with ThreadPoolExecutor(max_workers=2) as workers:
            pending = {
                ident: workers.submit(self.action, snapshot, hashlib.sha256(ident.encode()).hexdigest(),
                                      token=SERVER.execute_token, invoice_id=ident)
                for ident, snapshot in snapshots.items()
            }
            statuses = {ident: future.result()[0] for ident, future in pending.items()}
        self.assertEqual(sorted(statuses.values()), [200, 409])
        winner = next(ident for ident, status in statuses.items() if status == 200)
        loser = next(ident for ident, status in statuses.items() if status == 409)
        updated = self.snapshot(loser)
        self.assertEqual(updated["invoice"]["status"], "PENDING")
        self.assertIn(winner, {row["document"]["id"] for row in updated["history"] if row["status"] == "RELEASED"})

    def test_release_requires_the_full_amount(self):
        self.add_documents()
        snapshot = self.snapshot()
        key = hashlib.sha256(self.ref.encode()).hexdigest()
        status, details = self.action(snapshot, key, amount=999, token=SERVER.execute_token)
        self.assertEqual((status, details["code"]), (422, "amount_outside_invoice_bounds"))
        self.assertEqual(self.snapshot()["ledgerVersion"], snapshot["ledgerVersion"])

    def test_snapshot_is_invalidated_by_new_goods_receipt(self):
        self.add_documents()
        snapshot = self.snapshot()
        self.assertEqual(self.post_xml(receipt(self.po, self.ref + "-2"))[0], 202)
        key = hashlib.sha256(self.ref.encode()).hexdigest()
        status, problem = self.action(snapshot, key, token=SERVER.execute_token)
        self.assertEqual((status, problem["code"]), (409, "erp_snapshot_changed"))
        self.assertEqual(self.snapshot()["invoice"]["status"], "PENDING")

    def test_duplicate_goods_receipt_replays_or_rejects_changed_bytes(self):
        self.add_documents()
        snapshot = self.snapshot()
        exact = self.request("POST", "/api/v1/idoc/goods-receipts", body=receipt(self.po, self.ref),
                             headers={"Content-Type": "Application/XML"}, token=SERVER.ingest_token)
        self.assertEqual(exact[0], 202)
        self.assertEqual(self.post_xml(receipt(self.po, self.ref).replace(b"<MENGE>100", b"<MENGE>110"))[0], 409)
        self.assertEqual(self.snapshot()["ledgerVersion"], snapshot["ledgerVersion"])

    def test_hardened_xml_declines_dtd_duplicate_fields_encodings_and_oversize(self):
        valid = receipt(self.po, self.ref)
        item = re.search(rb'<E1MBXYI SEGMENT="1">.+?</E1MBXYI>', valid, flags=re.DOTALL)
        self.assertIsNotNone(item)
        document_type = b'<!DOCTYPE WMMBID02 [<!ELEMENT WMMBID02 ANY>]>'
        corrupted = (
            document_type + valid,
            valid.replace(b"<MENGE>100</MENGE>", b"<MENGE>100</MENGE><MENGE>100</MENGE>"),
            valid.replace(b"</IDOC>", item[0] + b"</IDOC>"),
            valid.replace(b"ITEM-TEST", b"ITEM-\xff"),
            b'<?xml version="1.0" encoding="UTF-16"?>' + valid,
        )
        for document in corrupted:
            with self.subTest(length=len(document)):
                self.assertEqual(self.post_xml(document)[0], 422)
        self.assertEqual(self.post_xml(valid + b" " * (64 * 1024))[0], 413)

    def test_json_unknown_duplicate_and_missing_fields_are_rejected(self):
        invalid = invoice(self.invoice, self.po) | {"unsupported": 1}
        self.assertEqual(self.request("POST", "/api/v1/invoices", invalid, token=SERVER.ingest_token)[0], 400)
        body = json.dumps(invoice(self.invoice, self.po)).encode()
        duplicate = body.replace(b'"total": 1000', b'"total": 1, "total": 1000')
        missing = body.replace(b'"total": 1000, ', b"")
        for malformed in (duplicate, missing):
            status, _ = self.request("POST", "/api/v1/invoices", body=malformed,
                                     headers={"Content-Type": "application/json"}, token=SERVER.ingest_token)
            self.assertEqual(status, 400)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dotnet", default=os.environ.get("AUTOOPS_DOTNET", "dotnet"))
    parser.add_argument("--api-only", action="store_true", help="Run HTTP edge checks without starting Postgres")
    parser.add_argument("--postgres-bin", type=Path, help="Use verified native Postgres binaries instead of Docker")
    args = parser.parse_args()
    if not ASSEMBLY.is_file():
        parser.error("build the ERP in Release configuration before running integration tests")

    work = ROOT / ".local"
    work.mkdir(exist_ok=True)
    global SERVER
    with tempfile.TemporaryDirectory(dir=work) as directory, contextlib.ExitStack() as stack:
        SERVER = ErpServer(args.dotnet, Path(directory), args.postgres_bin)
        if args.api_only:
            SERVER.environment["ConnectionStrings__Erp"] = "Host=127.0.0.1;Port=1;Timeout=1"
            stack.callback(SERVER.stop_api)
            SERVER.start_api(check_database=False)
            tests = unittest.TestSuite(ErpIntegrationTests(name) for name in (
                "test_openapi_describes_routes_and_idempotency_header",
                "test_action_authentication_runs_before_database_access",
                "test_hardened_xml_declines_dtd_duplicate_fields_encodings_and_oversize",
                "test_json_unknown_duplicate_and_missing_fields_are_rejected",
            ))
        else:
            stack.callback(SERVER.close)
            SERVER.start()
            tests = unittest.defaultTestLoader.loadTestsFromTestCase(ErpIntegrationTests)
        return 0 if unittest.TextTestRunner(verbosity=2).run(tests).wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
