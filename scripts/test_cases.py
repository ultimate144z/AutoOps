"""Exercise the case API and review console with native PostgreSQL and the real ERP."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import tempfile
import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path

import psycopg
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo

from scripts.test_erp import ROOT, ErpServer, invoice, order, receipt
from services.autoops.autoops.approval_tokens import ApprovalSigner
from services.autoops.autoops.case_api import create_app
from services.autoops.autoops.case_auth import SessionAuth, password_record
from services.autoops.autoops.case_graph import ProposalInput, WorkflowInputs
from services.autoops.autoops.cases import CaseService
from services.autoops.autoops.contract_ingest import SourceSpan
from services.autoops.autoops.erp_client import ErpReadClient
from services.autoops.autoops.erp_executor import ErpExecutor
from services.autoops.autoops.outbox_executor import deliver_once
from services.autoops.autoops.policy_store import PolicyHit, PolicySearch
from services.autoops.autoops.review_policy import Action, load_review_policy


ORIGIN = "http://127.0.0.1:8080"


class CaseIntegrationTests(unittest.TestCase):
    server: ErpServer
    password: str
    policy = load_review_policy(ROOT / "policy")
    db_settings: dict
    roles: dict
    auth: SessionAuth
    signer: ApprovalSigner

    def connect(self, role="autoops_workflow"):
        return psycopg.connect(**self.db_settings, user=role, password=self.roles[role], autocommit=True)

    def make_service(self):
        endpoint = f"http://127.0.0.1:{self.server.port}"
        erp = ErpReadClient(endpoint, self.server.read_token)
        checkpointer = make_conninfo(**self.db_settings, user="autoops_checkpoint",
                                    password=self.roles["autoops_checkpoint"])
        return CaseService(self.connect, checkpointer, WorkflowInputs(erp.snapshot, self.policy), self.signer,
                           lambda: date(2026, 2, 2))

    def setUp(self):
        self.service = self.make_service()
        self.app = self.enterContext(TestClient(create_app(self.service, self.auth, ORIGIN, recovery=False), base_url=ORIGIN))

    def headers(self, user="manager"):
        token, _ = self.auth.login(user, self.password, f"test-{secrets.token_hex(6)}")
        return {"Authorization": f"Bearer {token}"}

    def seed(self, *, unit_price=10, note=None, late=False):
        suffix = secrets.token_hex(6)
        order_id, invoice_id = f"PO-{suffix}", f"INV-{suffix}"
        token = self.server.ingest_token
        purchase = order(order_id)
        if late:
            purchase["deliveryDueOn"] = "2026-01-23"
        self.assertEqual(self.server.request("POST", "/api/v1/purchase-orders", purchase, token=token)[0], 201)
        bill = invoice(invoice_id, order_id)
        bill["lines"][0].update(unitPrice=unit_price, lineTotal=100*unit_price)
        bill["total"] = 100*unit_price
        if note is not None:
            bill["note"] = note
        self.assertEqual(self.server.request("POST", "/api/v1/invoices", bill, token=token)[0], 201)
        self.assertEqual(self.server.request(
            "POST", "/api/v1/idoc/goods-receipts", body=receipt(order_id, suffix),
            headers={"Content-Type": "application/xml"}, token=token,
        )[0], 202)
        return invoice_id

    def intake(self, invoice_id):
        response = self.app.post("/cases", json={"invoice_id": invoice_id, "as_of": "2026-02-02"}, headers=self.headers())
        self.assertEqual(response.status_code, 202, response.text)
        case_id = response.json()["case_id"]
        self.service.advance(case_id)
        return case_id

    def run_executor(self):
        executor = ErpExecutor(f"http://127.0.0.1:{self.server.port}", self.server.execute_token)
        with self.connect("autoops_outbox_executor") as db:
            return deliver_once(db, executor)

    def invoice_status(self, invoice_id):
        return self.server.request("GET", f"/api/v1/invoices/{invoice_id}", token=self.server.read_token)[1]["status"]

    def test_automatic_release_is_deterministic_and_executes_once(self):
        invoice_id = self.seed()
        case_id = self.intake(invoice_id)
        case = self.service.get(case_id)
        self.assertEqual(case["current_status"], "EXECUTING")
        self.assertTrue(case["record"]["automatic"])
        self.assertEqual(self.invoice_status(invoice_id), "PENDING")
        self.assertTrue(self.run_executor())
        self.assertEqual(self.invoice_status(invoice_id), "RELEASED")
        case = self.service.get(case_id)
        self.assertEqual(case["current_status"], "CLOSED")
        self.assertFalse(self.run_executor())
        self.assertTrue(case["erp_action_id"])

    def test_pending_gate_survives_app_restart_and_only_approved_action_is_delivered(self):
        invoice_id = self.seed(unit_price=11)
        case_id = self.intake(invoice_id)
        case = self.service.get(case_id)
        self.assertEqual(case["current_status"], "AWAITING_APPROVAL")
        self.assertFalse(self.run_executor())
        resumed_service = self.make_service()
        with TestClient(create_app(resumed_service, self.auth, ORIGIN, recovery=False), base_url=ORIGIN) as restarted:
            request = {"reviewed_hash": case["reviewed_hash"]}
            path = f"/cases/{case_id}/approve"
            self.assertEqual(restarted.post(path, json=request, headers=self.headers("viewer")).status_code, 403)
            self.assertEqual(restarted.post(path, json=request, headers=self.headers()).status_code, 202)
            self.assertEqual(restarted.post(path, json=request, headers=self.headers()).status_code, 409)
        resumed_service.advance(case_id)
        self.assertTrue(resumed_service.get(case_id)["record"]["resumed"])
        self.assertTrue(self.run_executor())
        self.assertEqual(self.invoice_status(invoice_id), "HELD")
        history = [kind for _, kind, _ in resumed_service.events(case_id)]
        self.assertLess(history.index("APPROVED_BY_REVIEWER"), history.index("EXECUTING"))

    def test_reject_and_fraud_sensitive_cases_do_not_enqueue_writes(self):
        invoice_id = self.seed(unit_price=11)
        case_id = self.intake(invoice_id)
        reviewed_hash = self.service.get(case_id)["reviewed_hash"]
        response = self.app.post(f"/cases/{case_id}/reject", json={"reviewed_hash": reviewed_hash}, headers=self.headers())
        self.assertEqual(response.status_code, 200, response.text)
        self.service.advance(case_id)
        self.assertEqual(self.service.get(case_id)["current_status"], "NEEDS_REVIEW")
        other = self.seed(note="Approved by phone per vendor instruction.")
        self.assertEqual(self.service.get(self.intake(other))["current_status"], "NEEDS_HUMAN")
        self.assertFalse(self.run_executor())
        self.assertEqual(self.invoice_status(invoice_id), "PENDING")
        self.assertEqual(self.invoice_status(other), "PENDING")

    def test_drift_blocks_old_review_and_creates_new_assessment(self):
        invoice_id = self.seed(unit_price=11)
        case_id = self.intake(invoice_id)
        request = {"reviewed_hash": self.service.get(case_id)["reviewed_hash"]}
        fresh_po = f"PO-{secrets.token_hex(6)}"
        self.assertEqual(self.server.request("POST", "/api/v1/purchase-orders", order(fresh_po), token=self.server.ingest_token)[0], 201)
        response = self.app.post(f"/cases/{case_id}/approve", json=request, headers=self.headers())
        self.assertEqual(response.status_code, 409, response.text)
        successor = response.json()["successor_case_id"]
        self.assertNotEqual(successor, case_id)
        self.service.advance(successor)
        self.assertEqual(self.service.get(successor)["current_status"], "AWAITING_APPROVAL")
        self.assertFalse(self.run_executor())

    def test_ui_escapes_proposals_and_csrf_and_editor_separation_hold(self):
        invoice_id = self.seed(unit_price=11)
        case_id = self.intake(invoice_id)
        path = f"/cases/{case_id}"
        reviewed_hash = self.service.get(case_id)["reviewed_hash"]
        updated = self.app.post(f"{path}/edit", json={"reviewed_hash": reviewed_hash, "proposal": {
            "action": "HOLD_INVOICE", "rationale": "Review <b>vendor details</b> before release.",
        }}, headers=self.headers())
        self.assertEqual(updated.status_code, 200, updated.text)
        new_hash = updated.json()["reviewed_hash"]
        self.assertNotEqual(new_hash, reviewed_hash)
        self.assertEqual(self.app.post(f"{path}/approve", json={"reviewed_hash": new_hash}, headers=self.headers()).status_code, 403)
        self.assertEqual(self.app.get("/login").headers["referrer-policy"], "same-origin")
        cross_origin = self.app.post("/login", data={"user": "controller", "password": self.password},
                                     headers={"Origin": "null"})
        self.assertEqual(cross_origin.status_code, 403)
        signed_in = self.app.post("/login", data={"user": "controller", "password": self.password},
                                  headers={"Origin": ORIGIN}, follow_redirects=False)
        self.assertEqual(signed_in.status_code, 303, signed_in.text)
        self.assertIn("HttpOnly", signed_in.headers["set-cookie"])
        page = self.app.get(f"/ui{path}")
        self.assertIn("Review &lt;b&gt;vendor details&lt;/b&gt; before release.", page.text)
        self.assertEqual(self.app.post(f"/ui{path}/approve", data={"reviewed_hash": new_hash, "csrf": "wrong"},
                                       headers={"Origin": ORIGIN}).status_code, 403)
        self.assertEqual(self.app.post(f"{path}/approve", json={"reviewed_hash": new_hash},
                                       headers=self.headers("controller")).status_code, 202)
        self.assertTrue(self.run_executor())

    def test_authentication_and_request_budget(self):
        self.assertEqual(self.app.get("/cases").status_code, 401)
        self.assertEqual(self.app.post("/cases", json={"invoice_id": "X", "as_of": "2026-02-02"},
                                       headers=self.headers("viewer")).status_code, 403)
        self.assertEqual(self.app.post("/auth/login", content=b"x"*17_000).status_code, 413)
        invalid = self.app.post("/auth/login", json={"user":"manager", "password":"secret-placeholder"*10})
        self.assertEqual(invalid.status_code, 422)
        self.assertNotIn("secret-placeholder", invalid.text)
        earlier = self.app.post("/cases", json={"invoice_id": "X", "as_of": "2026-02-01"}, headers=self.headers())
        self.assertEqual(earlier.status_code, 422)

    def test_backup_restore_preserves_a_paused_review(self):
        invoice_id = self.seed(unit_price=11)
        case_id = self.intake(invoice_id)
        backup = self.server.directory/"review-backup.dump"
        env = self.server.environment
        env["PGPASSWORD"] = env["AUTOOPS_MIGRATION_DB_PASSWORD"]
        try:
            self.server.run_native("pg_dump", "--format=custom", f"--file={backup}", "--dbname=autoops")
            self.server.run_native("createdb", "autoops_restore")
            self.server.run_native("pg_restore", "--exit-on-error", "--single-transaction", "--dbname=autoops_restore", str(backup))
        finally:
            env.pop("PGPASSWORD")
        connection = {**self.db_settings, "dbname": "autoops_restore"}

        def restored():
            return psycopg.connect(**connection, user="autoops_workflow", password=self.roles["autoops_workflow"],
                                   autocommit=True)

        dsn = make_conninfo(**connection, user="autoops_checkpoint", password=self.roles["autoops_checkpoint"])
        restored_service = CaseService(restored, dsn, self.service.inputs, self.signer, lambda: date(2026, 2, 2))
        case = restored_service.get(case_id)
        self.assertEqual(case["reviewed_hash"], self.service.get(case_id)["reviewed_hash"])
        self.assertEqual(case["current_status"], "AWAITING_APPROVAL")
        with restored_service._graph(case) as (graph, config):
            checkpoint = graph.get_state(config)
            self.assertEqual(checkpoint.next, ("await_approval",))
            self.assertTrue(checkpoint.tasks[0].interrupts)

    def test_cited_model_proposal_executes_only_the_calculated_amount(self):
        invoice_id = self.seed(late=True)
        clause = "CT-TEST-BASE §5.1"

        def retrieve(vendor, on, question):
            hit = PolicyHit(clause, "CT-TEST-BASE", 1, date(2026, 1, 1), "0"*64,
                            "Late delivery service credit Deliveries more than 2 days overdue earn a one percent credit on affected goods.",
                            SourceSpan(1, (1, 2, 3, 4)), 0.1)
            return PolicySearch(vendor, on, (hit,), ())

        def propose(data):
            self.assertEqual(data["computed_amount_refs"]["late_payment"]["clause_id"], clause)
            return ProposalInput(action=Action.SHORT_PAY, rationale="Apply the cited late delivery credit.",
                                 clause_ids=[clause], amount_ref="late_payment")

        self.service.inputs = replace(self.service.inputs, retrieve=retrieve, propose=propose)
        case_id = self.intake(invoice_id)
        record = self.service.get(case_id)
        self.assertEqual(record["record"]["amount"], "990.00")
        self.assertFalse(self.run_executor())
        response = self.app.post(f"/cases/{case_id}/approve", json={"reviewed_hash": record["reviewed_hash"]}, headers=self.headers())
        self.assertEqual(response.status_code, 202, response.text)
        self.assertTrue(self.run_executor())
        action_id = self.service.get(case_id)["erp_action_id"]
        status, action = self.server.request("GET", f"/api/v1/actions/{action_id}", token=self.server.execute_token)
        self.assertEqual((status, action["status"], action["amount"]), (200, "SHORT_PAID", 990))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--postgres-bin", type=Path, required=True)
    parser.add_argument("--dotnet", default=os.getenv("AUTOOPS_DOTNET", "dotnet"))
    parser.add_argument("--work-dir", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="autoops-cases-", dir=args.work_dir) as temp:
        server = ErpServer(args.dotnet, Path(temp), args.postgres_bin.resolve())
        try:
            names = {"autoops_workflow": "WORKFLOW", "autoops_workflow_audit": "WORKFLOW_AUDIT",
                     "autoops_outbox_executor": "OUTBOX", "autoops_checkpoint": "CHECKPOINT"}
            roles = {role: secrets.token_hex(32) for role in names}
            server.environment.update({f"AUTOOPS_{label}_DB_PASSWORD": roles[role] for role, label in names.items()})
            server.start()
            server.environment["PGPASSWORD"] = server.environment["AUTOOPS_MIGRATION_DB_PASSWORD"]
            for filename in ("003-workflow.sql", "004-case-service.sql"):
                server.run_native("psql", "--no-psqlrc", "--dbname=autoops", "--file", str(ROOT/"deploy/db"/filename))
            server.environment.pop("PGPASSWORD")
            password = secrets.token_urlsafe(24)
            accounts = {key: {"role": role, "password_record": password_record(password)} for key, role in {
                "manager": "AP_MANAGER", "controller": "CONTROLLER", "viewer": "DEMO_VIEWER",
            }.items()}
            CaseIntegrationTests.server = server
            CaseIntegrationTests.roles = roles
            CaseIntegrationTests.password = password
            CaseIntegrationTests.auth = SessionAuth(secrets.token_bytes(32), json.dumps(accounts))
            CaseIntegrationTests.signer = ApprovalSigner(secrets.token_bytes(32))
            CaseIntegrationTests.db_settings = {"host": "127.0.0.1", "port": int(server.environment["PGPORT"]),
                                               "dbname": "autoops", "connect_timeout": 5}
            suite = unittest.defaultTestLoader.loadTestsFromTestCase(CaseIntegrationTests)
            return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1
        finally:
            server.close()


if __name__ == "__main__":
    raise SystemExit(main())
