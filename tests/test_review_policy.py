from __future__ import annotations

import json
import unittest
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from services.autoops.autoops.contract_ingest import SourceSpan
from services.autoops.autoops.erp_client import ErpMatchSnapshot
from services.autoops.autoops.policy_store import PolicyHit, PolicySearch
from services.autoops.autoops.review_policy import (
    Action, ComputedAmount, Proposal, ReviewPolicyError, Role, guard_proposal, load_review_policy, verify_human_review,
)
from tests.test_matcher import CATALOG, build_case


class ReviewPolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
        cls.defaults = catalog["defaults"]
        cls.cases = {case["id"]: case["inputs"] for case in catalog["cases"]}
        cls.policy = load_review_policy(Path(__file__).resolve().parents[1] / "policy")

    def snapshot(self, case: str = "CUR-001") -> ErpMatchSnapshot:
        invoice, context = build_case(self.defaults, self.cases[case])
        return ErpMatchSnapshot(12, 1, "PENDING", invoice, context)

    def guard(self, snapshot, action, **kwargs):
        proposal_fields = {name: kwargs.pop(name) for name in ("clause_ids", "amount_ref", "vendor_draft") if name in kwargs}
        return guard_proposal(case_id="CASE-17", snapshot=snapshot, policy=self.policy,
                              proposal=Proposal(action, "Review the verified invoice evidence.", **proposal_fields), **kwargs)

    def computed(self, snapshot, amount: str, action: Action = Action.SHORT_PAY) -> ComputedAmount:
        return ComputedAmount(action, Decimal(amount), snapshot.invoice.currency, snapshot.invoice.invoice_id,
                              snapshot.ledger_version, snapshot.invoice_version, snapshot.context.as_of)

    def test_clean_proposal_still_requires_human_review_and_uses_erp_total(self):
        snapshot = self.snapshot()
        resolution = self.guard(snapshot, Action.RELEASE)
        self.assertEqual(resolution.amount, Decimal("1000.00"))
        self.assertEqual(resolution.eligible_approvers, (Role.AP_CLERK, Role.AP_MANAGER, Role.CONTROLLER))
        verify_human_review(resolution, actor_id="clerk-1", role=Role.AP_CLERK,
                            reviewed_hash=resolution.payload_hash, latest=snapshot)
        with self.assertRaisesRegex(ReviewPolicyError, "requires a matching exception"):
            self.guard(snapshot, Action.REJECT)

    def test_current_erp_status_limits_writes(self):
        for state in ("HELD", "RELEASED", "REJECTED"):
            with self.subTest(state=state), self.assertRaisesRegex(ReviewPolicyError, "not eligible"):
                self.guard(replace(self.snapshot(), invoice_status=state), Action.HOLD)

    def test_intersects_all_findings_and_escalates_bank_or_off_system_claims(self):
        snapshot = self.snapshot("CUR-003")
        with self.assertRaisesRegex(ReviewPolicyError, "forbidden"):
            self.guard(snapshot, Action.RELEASE)
        for case in ("CUR-020", "CUR-022"):
            with self.subTest(case=case):
                snapshot = self.snapshot(case)
                with self.assertRaisesRegex(ReviewPolicyError, "require escalation"):
                    self.guard(snapshot, Action.HOLD)
                self.assertEqual(self.guard(snapshot, Action.ESCALATE).eligible_approvers, ())
        mixed = self.snapshot("CUR-003")
        mixed = replace(mixed, context=replace(mixed.context, movements=()))
        with self.assertRaisesRegex(ReviewPolicyError, "forbidden"):
            self.guard(mixed, Action.SHORT_PAY, amount_ref="price", computed={"price": self.computed(mixed, "1000")})

    def test_accepts_only_an_amount_bound_to_current_action_and_snapshot(self):
        snapshot = self.snapshot("CUR-003")
        value = self.computed(snapshot, "1000.00")
        resolution = self.guard(snapshot, Action.SHORT_PAY, amount_ref="price", computed={"price": value})
        self.assertEqual(resolution.amount, Decimal("1000.00"))
        self.assertEqual(resolution.eligible_approvers, (Role.AP_MANAGER, Role.CONTROLLER))
        for stale in (replace(value, ledger_version=11), replace(value, invoice_id="INV-99"),
                      replace(value, action=Action.CREDIT_MEMO), replace(value, currency="EUR"),
                      replace(value, as_of=date(2026, 1, 1))):
            with self.subTest(stale=stale), self.assertRaisesRegex(ReviewPolicyError, "does not match"):
                self.guard(snapshot, Action.SHORT_PAY, amount_ref="price", computed={"price": stale})
        with self.assertRaisesRegex(ReviewPolicyError, "outside"):
            self.guard(snapshot, Action.SHORT_PAY, amount_ref="price",
                       computed={"price": replace(value, amount=snapshot.invoice.total)})
        with self.assertRaisesRegex(ReviewPolicyError, "amount reference"):
            self.guard(snapshot, Action.SHORT_PAY)

    def test_policy_sensitive_amount_has_current_retrieved_clause_evidence(self):
        snapshot = self.snapshot("CUR-019")
        clause = "CT-017-BASE §6.1"
        hit = PolicyHit(clause, "CT-017-BASE", 1, date(2026, 1, 1), "a" * 64, "Early payment term",
                        SourceSpan(1, (1, 1, 2, 2)), 0.2)
        evidence = PolicySearch(snapshot.invoice.vendor_id, snapshot.context.as_of, (hit,), ())
        amounts = {"discounted": self.computed(snapshot, "980")}
        resolution = self.guard(snapshot, Action.SHORT_PAY, amount_ref="discounted", computed=amounts,
                                clause_ids=(clause,), evidence=evidence)
        self.assertEqual(resolution.citations, ((clause, "a" * 64),))
        for scope in (replace(evidence, vendor_id="V-999"), replace(evidence, as_of=date(2026, 1, 1))):
            with self.subTest(scope=scope), self.assertRaisesRegex(ReviewPolicyError, "different vendor or date"):
                self.guard(snapshot, Action.SHORT_PAY, amount_ref="discounted", computed=amounts,
                           clause_ids=(clause,), evidence=scope)
        with self.assertRaisesRegex(ReviewPolicyError, "outside the retrieved evidence"):
            self.guard(snapshot, Action.SHORT_PAY, amount_ref="discounted", computed=amounts,
                       clause_ids=("CT-017-FORGED §6.1",), evidence=evidence)
        with self.assertRaisesRegex(ReviewPolicyError, "available contract evidence"):
            self.guard(snapshot, Action.SHORT_PAY, amount_ref="discounted", computed=amounts,
                       clause_ids=(clause,), evidence=replace(evidence, quarantined_clause_ids=("CT-017-AMD §9.1",)))

    def test_rechecks_authority_editor_payload_and_erp_drift(self):
        snapshot = self.snapshot()
        resolution = self.guard(snapshot, Action.RELEASE, editor_id="clerk-1")
        good = {"actor_id": "manager-1", "role": Role.AP_MANAGER, "reviewed_hash": resolution.payload_hash,
                "latest": snapshot}
        verify_human_review(resolution, **good)
        for changes in ({"actor_id": "clerk-1"}, {"role": Role.AUDITOR}, {"role": "AP_MANAGER"},
                        {"reviewed_hash": "0" * 64}, {"latest": replace(snapshot, ledger_version=13)},
                        {"latest": replace(snapshot, context=replace(snapshot.context,
                                                                      as_of=snapshot.context.as_of + timedelta(days=1)))}):
            with self.subTest(changes=changes), self.assertRaises(ReviewPolicyError):
                verify_human_review(resolution, **(good | changes))
        changed = replace(resolution, proposal=replace(resolution.proposal, rationale="New reason"))
        with self.assertRaisesRegex(ReviewPolicyError, "payload changed"):
            verify_human_review(changed, **good)

    def test_role_limits_apply_to_invoice_total_and_usd(self):
        cases = [("USD", "5000", Role.AP_CLERK), ("USD", "5000.01", Role.AP_MANAGER),
                 ("USD", "50000.01", Role.CONTROLLER), ("EUR", "1000", Role.CONTROLLER)]
        for currency, amount, minimum in cases:
            with self.subTest(currency=currency, amount=amount):
                self.assertEqual(self.policy.approvers(Action.HOLD, currency, Decimal(amount))[0], minimum)
        self.assertEqual(self.policy.approvers(Action.ESCALATE, "USD", Decimal("1")), ())
