from __future__ import annotations

import json
import unittest
from dataclasses import replace
from pathlib import Path

from services.autoops.autoops.approval_tokens import TTL_SECONDS, ApprovalSigner, ApprovalTokenError
from services.autoops.autoops.erp_client import ErpMatchSnapshot
from services.autoops.autoops.review_policy import Action, Proposal, ReviewPolicyError, Role, guard_proposal, load_review_policy
from tests.test_matcher import CATALOG, build_case


class ApprovalTokenTests(unittest.TestCase):
    now = 1_800_000_000

    def setUp(self) -> None:
        defaults = json.loads(CATALOG.read_text(encoding="utf-8"))["defaults"]
        invoice, context = build_case(defaults, {})
        self.snapshot = ErpMatchSnapshot(9, 1, "PENDING", invoice, context)
        self.signer = ApprovalSigner(bytes(range(32)))
        self.review = guard_proposal(
            case_id="CASE-17", snapshot=self.snapshot, proposal=Proposal(Action.RELEASE, "Matched invoice"),
            policy=load_review_policy(Path(__file__).resolve().parents[1] / "policy"),
        )

    def issue(self, **kwargs) -> str:
        arguments = {"actor_id": "clerk-1", "role": Role.AP_CLERK, "latest": self.snapshot,
                     "reviewed_hash": self.review.payload_hash, "now": self.now}
        return self.signer.issue(self.review, **(arguments | kwargs))

    def test_authenticates_bound_claims_with_unique_nonce(self) -> None:
        first = self.signer.check(self.issue(), self.review, latest=self.snapshot, now=self.now + 1)
        second = self.signer.check(self.issue(), self.review, latest=self.snapshot, now=self.now + 1)
        self.assertEqual((first.case_id, first.payload_hash, first.approver_id, first.role, first.exp),
                         ("CASE-17", self.review.payload_hash, "clerk-1", Role.AP_CLERK, self.now + TTL_SECONDS))
        self.assertNotEqual(first.jti, second.jti)

    def test_rejects_wrong_key_expired_token_and_invalid_encoding(self) -> None:
        token = self.issue()
        with self.assertRaisesRegex(ApprovalTokenError, "signature"):
            ApprovalSigner(bytes(reversed(range(32)))).check(token, self.review, latest=self.snapshot, now=self.now)
        for invalid in (token + ".junk", token.replace("v1.", "v2.", 1), token + "=", "é", "x" * 1025):
            with self.subTest(invalid=invalid[:32]), self.assertRaises(ApprovalTokenError):
                self.signer.check(invalid, self.review, latest=self.snapshot, now=self.now)
        for time_point in (self.now - 1, self.now + TTL_SECONDS):
            with self.subTest(time_point=time_point), self.assertRaisesRegex(ApprovalTokenError, "validity window"):
                self.signer.check(token, self.review, latest=self.snapshot, now=time_point)

    def test_rejects_different_case_edit_and_state_drift(self) -> None:
        token = self.issue()
        with self.assertRaisesRegex(ApprovalTokenError, "different case"):
            self.signer.check(token, replace(self.review, case_id="CASE-99"), latest=self.snapshot, now=self.now)
        with self.assertRaisesRegex(ReviewPolicyError, "payload changed"):
            self.signer.check(token, replace(self.review, editor_id="manager-2"), latest=self.snapshot, now=self.now)
        with self.assertRaisesRegex(ReviewPolicyError, "ERP state changed"):
            self.signer.check(token, self.review, latest=replace(self.snapshot, ledger_version=10), now=self.now)

    def test_requires_authorized_reviewer_at_issue(self) -> None:
        with self.assertRaisesRegex(ReviewPolicyError, "lacks authority"):
            self.issue(role=Role.AUDITOR)
