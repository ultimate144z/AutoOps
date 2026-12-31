"""Check approval consumption and outbox persistence against disposable PostgreSQL."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import psycopg
from psycopg import errors
from psycopg.conninfo import make_conninfo

from scripts.test_erp import ErpServer, ROOT, invoice, order, receipt
from services.autoops.autoops.approval_store import ApprovalConflict, enqueue_approved_action, stage_review
from services.autoops.autoops.approval_tokens import TTL_SECONDS, ApprovalSigner, ApprovalTokenError
from services.autoops.autoops.erp_client import ErpMatchSnapshot, ErpReadClient
from services.autoops.autoops.erp_executor import ErpExecutor
from services.autoops.autoops.outbox_executor import deliver_once
from services.autoops.autoops.review_policy import Action, Proposal, Role, guard_proposal, load_review_policy
from tests.test_matcher import CATALOG, build_case


class ApprovalDatabaseTests(unittest.TestCase):
    connection: dict
    password: str
    audit_password: str
    executor_password: str
    database: ErpServer
    defaults = json.loads(CATALOG.read_text(encoding="utf-8"))["defaults"]
    policy = load_review_policy(ROOT / "policy")

    def setUp(self) -> None:
        with self.admin() as database:
            database.execute("TRUNCATE autoops.outbox, autoops.review_case")
        self.signer = ApprovalSigner(secrets.token_bytes(32))
        self.case_id = f"CASE-{secrets.token_hex(5)}"
        invoice, context = build_case(self.defaults, {"invoice": {"id": f"INV-{secrets.token_hex(5)}"}})
        self.snapshot = ErpMatchSnapshot(20, 2, "PENDING", invoice, context)
        self.resolution = self.guard(Proposal(Action.RELEASE, "Verified all matching evidence"))

    def guard(self, proposal: Proposal, *, review_revision: int = 1, editor_id: str | None = None):
        return guard_proposal(case_id=self.case_id, snapshot=self.snapshot, proposal=proposal, policy=self.policy,
                              review_revision=review_revision, editor_id=editor_id)

    def db(self, *, audit: bool = False):
        return psycopg.connect(**self.connection, user="autoops_workflow_audit" if audit else "autoops_workflow",
                               password=self.audit_password if audit else self.password)

    def admin(self):
        return psycopg.connect(**self.connection, user="autoops_migrator",
                               password=self.database.environment["AUTOOPS_MIGRATION_DB_PASSWORD"])

    def executor_db(self):
        return psycopg.connect(**self.connection, user="autoops_outbox_executor", password=self.executor_password)

    def live_case(self):
        ref = secrets.token_hex(6)
        invoice_id, po_id = f"INV-{ref}", f"PO-{ref}"
        request = self.database.request
        ingest = self.database.ingest_token
        self.assertEqual(request("POST", "/api/v1/purchase-orders", order(po_id), token=ingest)[0], 201)
        self.assertEqual(request("POST", "/api/v1/invoices", invoice(invoice_id, po_id), token=ingest)[0], 201)
        self.assertEqual(request("POST", "/api/v1/idoc/goods-receipts", body=receipt(po_id, ref),
                                 headers={"Content-Type": "application/xml"}, token=ingest)[0], 202)
        client = ErpReadClient(f"http://127.0.0.1:{self.database.port}", self.database.read_token)
        self.snapshot = client.snapshot(invoice_id, date(2026, 2, 2))
        self.resolution = self.guard(Proposal(Action.RELEASE, "Verified all matching evidence"))
        self.stage()
        return self.enqueue(self.issue())

    def worker_environment(self) -> dict:
        return {
            **os.environ,
            "AUTOOPS_OUTBOX_DB_DSN": make_conninfo(**self.connection, user="autoops_outbox_executor",
                                                password=self.executor_password),
            "AUTOOPS_ERP_URL": f"http://127.0.0.1:{self.database.port}",
            "AUTOOPS_ERP_EXECUTE_TOKEN": self.database.execute_token,
        }

    def queue(self):
        with self.db(audit=True) as database:
            return database.execute(
                "SELECT status, attempts, erp_action_id, last_error FROM autoops.outbox WHERE case_id = %s",
                (self.case_id,),
            ).fetchone()

    def issue(self, *, actor: str = "clerk-1", now: int | None = None) -> str:
        return self.signer.issue(self.resolution, actor_id=actor, role=Role.AP_CLERK,
                                 reviewed_hash=self.resolution.payload_hash, latest=self.snapshot,
                                 now=int(time.time()) if now is None else now)

    def enqueue(self, token: str) -> str:
        with self.db() as database:
            return enqueue_approved_action(database, signer=self.signer, token=token,
                                           resolution=self.resolution, latest=self.snapshot)

    def recorded(self):
        with self.db(audit=True) as database:
            return database.execute(
                """SELECT c.status, o.idempotency_key, o.action, o.amount, o.approver_id, o.ledger_version,
                          o.invoice_version, o.payload_hash
                   FROM autoops.review_case AS c LEFT JOIN autoops.outbox AS o USING (case_id) WHERE c.case_id = %s""",
                (self.resolution.case_id,),
            ).fetchall()

    def stage(self):
        with self.db() as database:
            stage_review(database, self.resolution)

    def test_concurrent_approvals_write_one_intent_and_replay_is_denied(self) -> None:
        self.stage()
        tokens = [self.issue(actor=actor) for actor in ("clerk-1", "clerk-2")]

        def compete(token):
            try:
                return self.enqueue(token)
            except ApprovalConflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            result = list(pool.map(compete, tokens))
        self.assertEqual(result.count(None), 1)
        winner = 1 if result[0] is None else 0
        self.assertEqual(self.recorded(), [("EXECUTING", result[winner], Action.RELEASE.value, Decimal("1000.00"),
                                            f"clerk-{winner + 1}", 20, 2, self.resolution.payload_hash)])
        with self.assertRaises(ApprovalConflict):
            self.enqueue(tokens[winner])

    def test_stale_grant_after_edit_preserves_pending_state(self) -> None:
        self.stage()
        previous = self.resolution.payload_hash
        old_token = self.issue()
        edited = self.guard(Proposal(Action.HOLD, "Request a manual invoice check"), review_revision=2, editor_id="clerk-2")
        with self.db() as database:
            stage_review(database, edited, previous_hash=previous)
        with self.assertRaises(ApprovalConflict):
            self.enqueue(old_token)
        self.assertEqual(self.recorded(), [("AWAITING_APPROVAL", None, None, None, None, None, None, None)])
        self.resolution = edited
        self.assertEqual(self.enqueue(self.issue()), self.recorded()[0][1])

    def test_prior_editors_cannot_approve_and_reverted_content_gets_fresh_revision(self) -> None:
        original = self.resolution
        self.stage()
        original_token = self.issue()
        changed = self.guard(Proposal(Action.HOLD, "Confirm the supplier reference"),
                             review_revision=2, editor_id="clerk-2")
        reverted = self.guard(original.proposal, review_revision=3, editor_id="clerk-3")
        with self.db() as database:
            stage_review(database, changed, previous_hash=original.payload_hash)
            stage_review(database, reverted, previous_hash=changed.payload_hash)
        self.assertNotEqual(original.payload_hash, reverted.payload_hash)
        with self.assertRaises(ApprovalConflict):
            self.enqueue(original_token)
        self.resolution = reverted
        with self.assertRaisesRegex(ApprovalConflict, "editor"):
            self.enqueue(self.issue(actor="clerk-2"))
        self.assertEqual(self.recorded()[0][0], "AWAITING_APPROVAL")
        self.assertEqual(self.enqueue(self.issue()), self.recorded()[0][1])

    def test_constraint_failure_rolls_back_case_transition(self) -> None:
        self.resolution = replace(self.resolution, amount=None)
        self.stage()
        with self.assertRaises(errors.CheckViolation):
            self.enqueue(self.issue())
        self.assertEqual(self.recorded(), [("AWAITING_APPROVAL", None, None, None, None, None, None, None)])

    def test_expired_grant_cannot_enqueue(self) -> None:
        self.stage()
        with self.assertRaisesRegex(ApprovalTokenError, "validity window"):
            self.enqueue(self.issue(now=int(time.time()) - TTL_SECONDS))
        self.assertEqual(self.recorded(), [("AWAITING_APPROVAL", None, None, None, None, None, None, None)])

    def test_one_case_per_invoice_and_read_only_auditor(self) -> None:
        self.stage()
        with self.assertRaises(ApprovalConflict), self.db() as database:
            stage_review(database, replace(self.resolution, case_id="CASE-SECOND"))
        with self.assertRaises(errors.InsufficientPrivilege), self.db(audit=True) as audit:
            audit.execute("UPDATE autoops.review_case SET status = 'EXECUTING' WHERE false")
        with self.assertRaises(errors.InsufficientPrivilege), self.executor_db() as executor:
            executor.execute("INSERT INTO autoops.outbox SELECT * FROM autoops.outbox WHERE false")
        with self.assertRaises(errors.InsufficientPrivilege), self.db() as workflow:
            workflow.execute("UPDATE autoops.outbox SET status = 'DONE' WHERE false")

    def test_crash_after_erp_write_recovers_original_action_and_marks_done(self) -> None:
        key = self.live_case()
        # Exit without cleanup after ERP commits and before the outbox records completion.
        crash_script = """
import os
import psycopg
from services.autoops.autoops.erp_executor import ErpExecutor
from services.autoops.autoops.outbox_executor import claim_action
with psycopg.connect(os.environ['AUTOOPS_OUTBOX_DB_DSN'], autocommit=True) as database:
    lease = claim_action(database)
    action = ErpExecutor(os.environ['AUTOOPS_ERP_URL'], os.environ['AUTOOPS_ERP_EXECUTE_TOKEN']).deliver(lease.action)
print(action, flush=True)
os._exit(31)
"""
        result = subprocess.run([sys.executable, "-c", crash_script], cwd=ROOT, env=self.worker_environment(),
                                capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(result.returncode, 31, result.stderr)
        first_action = result.stdout.strip()
        self.assertRegex(first_action, r"^[0-9a-f]{32}$")
        self.assertEqual(self.queue(), ("DELIVERING", 1, None, None))
        self.database.stop_api()
        self.database.start_api()
        with self.admin() as database:
            database.execute("UPDATE autoops.outbox SET lease_ends_at = clock_timestamp() - interval '1 second' "
                             "WHERE idempotency_key = %s", (key,))
        result = subprocess.run([sys.executable, "-m", "scripts.run_outbox", "--once"], cwd=ROOT,
                                env=self.worker_environment(), capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.queue(), ("DONE", 2, first_action, None))
        self.assertEqual(self.recorded()[0][0], "CLOSED")
        with self.admin() as database:
            self.assertEqual(database.execute('SELECT "Id" FROM erp.actions WHERE "InvoiceId" = %s',
                                              (self.snapshot.invoice.invoice_id,)).fetchall(), [(first_action,)])

    def test_unavailable_erp_requeues_then_delivers_after_retry(self) -> None:
        key = self.live_case()
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            with self.executor_db() as database:
                self.assertTrue(deliver_once(database, ErpExecutor(f"http://127.0.0.1:{port}", self.database.execute_token)))
        self.assertEqual(self.queue(), ("PENDING", 1, None, "erp_unavailable"))
        self.assertEqual(self.recorded()[0][0], "EXECUTING")
        with self.admin() as database:
            database.execute("UPDATE autoops.outbox SET available_at = clock_timestamp() - interval '1 second' "
                             "WHERE idempotency_key = %s", (key,))
        with self.executor_db() as database:
            self.assertTrue(deliver_once(database, ErpExecutor(f"http://127.0.0.1:{self.database.port}",
                                                               self.database.execute_token)))
        self.assertEqual(self.queue()[:2], ("DONE", 2))

    def test_erp_version_drift_blocks_stale_execution(self) -> None:
        self.live_case()
        self.assertEqual(self.database.request("POST", "/api/v1/purchase-orders", order(f"PO-{secrets.token_hex(6)}"),
                                               token=self.database.ingest_token)[0], 201)
        with self.executor_db() as database:
            self.assertTrue(deliver_once(database, ErpExecutor(f"http://127.0.0.1:{self.database.port}",
                                                               self.database.execute_token)))
        self.assertEqual(self.queue(), ("BLOCKED", 1, None, "erp_http_409"))
        self.assertEqual(self.recorded()[0][0], "NEEDS_REVIEW")
        with self.admin() as database:
            self.assertIsNone(database.execute('SELECT "Id" FROM erp.actions WHERE "InvoiceId" = %s',
                                               (self.snapshot.invoice.invoice_id,)).fetchone())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--postgres-bin", required=True, type=Path)
    parser.add_argument("--dotnet", default=os.environ.get("AUTOOPS_DOTNET", "dotnet"))
    parser.add_argument("--work-dir", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="autoops-approvals-", dir=args.work_dir) as temporary:
        database = ErpServer(args.dotnet, Path(temporary), args.postgres_bin.resolve())
        try:
            database.start()
            ApprovalDatabaseTests.database = database
            ApprovalDatabaseTests.password = secrets.token_hex(32)
            ApprovalDatabaseTests.audit_password = secrets.token_hex(32)
            ApprovalDatabaseTests.executor_password = secrets.token_hex(32)
            database.environment.update({
                "PGPASSWORD": database.environment["AUTOOPS_MIGRATION_DB_PASSWORD"],
                "AUTOOPS_WORKFLOW_DB_PASSWORD": ApprovalDatabaseTests.password,
                "AUTOOPS_WORKFLOW_AUDIT_DB_PASSWORD": ApprovalDatabaseTests.audit_password,
                "AUTOOPS_OUTBOX_DB_PASSWORD": ApprovalDatabaseTests.executor_password,
            })
            try:
                database.run_native("psql", "--no-psqlrc", "--dbname=autoops", "--file",
                                    str(ROOT / "deploy/db/003-workflow.sql"))
            finally:
                database.environment.pop("PGPASSWORD")
            ApprovalDatabaseTests.connection = {
                "host": "127.0.0.1", "port": int(database.environment["PGPORT"]), "dbname": "autoops", "connect_timeout": 5,
                "options": "-c statement_timeout=10000 -c lock_timeout=5000",
            }
            suite = unittest.defaultTestLoader.loadTestsFromTestCase(ApprovalDatabaseTests)
            return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1
        finally:
            database.close()


if __name__ == "__main__":
    raise SystemExit(main())
