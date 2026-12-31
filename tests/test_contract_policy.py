import unittest
from dataclasses import replace
from datetime import date

from services.autoops.autoops.contract_policy import (
    ContractClause,
    ContractPolicyError,
    select_effective_clauses,
)


class EffectiveContractTests(unittest.TestCase):
    def setUp(self):
        self.start = date(2026, 1, 1)
        self.amendment_date = date(2026, 2, 1)
        self.base = ContractClause("V-017", "CT-BASE", 1, self.start, "CT-BASE §4.3", "Unit price is USD 10.")
        self.amendment = ContractClause(
            "V-017", "CT-AMD", 2, self.amendment_date, "CT-AMD §4.3", "Unit price is USD 11.",
            (self.base.clause_id,),
        )

    def select(self, clauses, as_of=None):
        return select_effective_clauses(clauses, vendor_id="V-017", as_of=as_of or self.amendment_date)

    def test_amendment_applies_on_its_effective_date(self):
        documents = (self.amendment, self.base)
        self.assertEqual(self.select(documents, date(2026, 1, 31)).available, (self.base,))
        self.assertEqual(self.select(documents).available, (self.amendment,))

    def test_vendor_scope_ignores_the_same_clause_id_for_another_vendor(self):
        foreign = replace(self.base, vendor_id="V-018", text="Unit price is USD 29.")
        self.assertEqual(self.select((foreign, self.base)).available, (self.base,))
        self.assertEqual(self.select((foreign,)).available, ())

    def test_later_revision_resolves_same_day_amendment(self):
        same_day = replace(self.amendment, effective_from=self.start)
        self.assertEqual(self.select((self.base, same_day), self.start).available, (same_day,))

    def test_effective_quarantine_suppresses_previous_terms(self):
        quarantine = replace(self.amendment, text=None)
        current = self.select((self.base, quarantine))
        self.assertEqual(current.available, ())
        self.assertEqual(current.quarantined_clause_ids, (quarantine.clause_id,))
        self.assertEqual(self.select((self.base, quarantine), self.start).available, (self.base,))

    def test_current_amendment_chain_and_unrelated_clause_both_remain(self):
        later = replace(
            self.amendment, doc_id="CT-AMD2", clause_id="CT-AMD2 §4.3", version=3,
            effective_from=date(2026, 3, 1), supersedes=(self.amendment.clause_id,),
        )
        freight = replace(self.base, clause_id="CT-BASE §5", text="Freight is capped at USD 30.")
        self.assertEqual(
            self.select((freight, self.base, later, self.amendment), date(2026, 3, 1)).available,
            (later, freight),
        )

    def test_competing_amendments_require_evidence_before_a_resolution(self):
        competing = replace(self.amendment, doc_id="CT-OTHER", clause_id="CT-OTHER §4.3", text="Price is USD 12.")
        with self.assertRaisesRegex(ContractPolicyError, "Competing amendments"):
            self.select((self.base, self.amendment, competing))

        consolidated = replace(
            self.amendment, doc_id="CT-FINAL", clause_id="CT-FINAL §4.3", version=3,
            supersedes=(self.amendment.clause_id, competing.clause_id),
        )
        self.assertEqual(self.select((self.base, self.amendment, competing, consolidated)).available, (consolidated,))

    def test_amendment_cannot_target_a_foreign_or_future_clause(self):
        for outside in (
            replace(self.base, vendor_id="V-018"),
            replace(self.base, effective_from=date(2026, 3, 1)),
        ):
            with self.subTest(outside=outside), self.assertRaisesRegex(ContractPolicyError, "outside"):
                self.select((outside, self.amendment))

    def test_amendment_cannot_point_to_a_same_day_revision_with_equal_version(self):
        invalid = replace(self.amendment, effective_from=self.start, version=self.base.version)
        with self.assertRaisesRegex(ContractPolicyError, "must follow"):
            self.select((self.base, invalid))

    def test_duplicate_effective_ids_are_rejected(self):
        duplicate = replace(self.base, doc_id="CT-DUPLICATE")
        with self.assertRaisesRegex(ContractPolicyError, "same effective clause ID"):
            self.select((self.base, duplicate))

    def test_clause_identifier_rejects_hidden_characters(self):
        with self.assertRaises(ValueError):
            replace(self.base, clause_id="CT-BASE \u200b§4.3")
