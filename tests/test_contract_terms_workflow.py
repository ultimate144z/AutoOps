import unittest
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from langgraph.checkpoint.memory import InMemorySaver

from eval.workflow_eval import ROOT, dataset
from services.autoops.autoops.case_graph import (GRAPH_VERSION, STATE_SCHEMA_VERSION, ProposalInput, WorkflowInputs,
                                                 build_case_graph, restore_evidence)
from services.autoops.autoops.late_terms import LateCreditTerms, TermReading
from services.autoops.autoops.review_policy import Action, load_review_policy
from services.autoops.autoops.settlements import approved_amounts
from services.autoops.autoops.term_reader import ReaderUnavailable


LATE = next(case for case in dataset("dev") if case.category == "late")  # Received 4 days after the due date.
STANDARD = "Late delivery service credit Deliveries more than 3 days overdue earn a one percent credit on affected goods."
AMENDMENT = "Amended late delivery credit A receipt more than four days overdue earns a two percent credit."
PLAIN = "Late delivery service credit Goods more than 3 days late earn a 2% credit on their price."
UNUSUAL = "Late delivery service credit A 2% credit on late goods is payable when more than 3 days have gone by."
POLICY = load_review_policy(ROOT / "policy")


def run(text, reader=None, propose=None, quarantined=(), snapshot=LATE.snapshot):
    hit = replace(LATE.evidence.hits[0], text=text)
    evidence = replace(LATE.evidence, hits=(hit,), quarantined_clause_ids=quarantined)
    inputs = WorkflowInputs(lambda invoice, on: snapshot, POLICY, lambda vendor, on, query: evidence,
                            propose=propose, read_terms=reader)
    graph = build_case_graph(InMemorySaver(), inputs)
    config = {"configurable": {"thread_id": "T"}}
    graph.invoke({"case_id": "CASE-T", "invoice_id": LATE.snapshot.invoice.invoice_id,
                  "as_of": LATE.snapshot.context.as_of.isoformat(), "graph_version": GRAPH_VERSION,
                  "state_schema_version": STATE_SCHEMA_VERSION}, config)
    return graph.get_state(config).values


def amount(state):
    values = approved_amounts(LATE.snapshot, restore_evidence(state["evidence"]), state["proposal"]["clause_ids"],
                              state.get("term_reading"))
    return values[state["proposal"]["amount_ref"]].amount


class ContractTermWorkflowTests(unittest.TestCase):
    total = LATE.snapshot.invoice.total

    def test_the_standard_contract_wording_never_needs_the_model(self):
        def reader(text, *, case_id):
            self.fail("The model must not be called")

        state = run(STANDARD, reader)
        self.assertEqual((state["outcome"], state["contract_terms"]["source"]), ("REVIEW", "patterns"))
        self.assertEqual(amount(state), (self.total * Decimal("0.99")).quantize(Decimal("0.01")))

    def test_the_standard_amendment_is_calculated_with_and_without_a_model(self):
        """The frozen follow-up set caught this: the model was skipped for the amendment, but nothing else read it."""
        order, = LATE.snapshot.context.orders
        earlier = replace(order, delivery_due_on=order.delivery_due_on - timedelta(days=1))
        five_days_late = replace(LATE.snapshot, context=replace(LATE.snapshot.context, orders=(earlier,)))

        def reader(text, *, case_id):
            self.fail("The model must not be called")

        for configured in (None, reader):
            with self.subTest(model=configured is not None):
                state = run(AMENDMENT, configured, snapshot=five_days_late)
                self.assertEqual(state.get("contract_terms"), {"grace_days": 4, "credit_pct": "2", "days_late": 5, "source": "patterns"})
                self.assertEqual(state["outcome"], "REVIEW")
                on_time = run(AMENDMENT, configured)
                self.assertEqual((on_time["outcome"], on_time["reason"]), ("NEEDS_HUMAN", "no_credit_due_under_contract"))

    def test_the_model_is_a_second_reader_for_wording_the_patterns_can_read(self):
        state = run(PLAIN, lambda text, *, case_id: TermReading("more than 3 days late", "2%", model_grace_days=9))
        self.assertEqual((state["outcome"], state["contract_terms"]["source"]), ("REVIEW", "patterns_and_model"))
        self.assertEqual(state["contract_terms"]["grace_days"], 3)

        vetoed = run(PLAIN, lambda text, *, case_id: None)
        self.assertEqual((vetoed["outcome"], vetoed["reason"]), ("NEEDS_HUMAN", "contract_term_needs_review"))
        self.assertNotIn("proposal", vetoed)

    def test_two_readings_that_disagree_go_to_a_person(self):
        with patch("services.autoops.autoops.settlements.resolve_reading", return_value=LateCreditTerms(2, Decimal("2"))):
            state = run(PLAIN, lambda text, *, case_id: TermReading("more than 3 days late", "2%"))
        self.assertEqual((state["outcome"], state["reason"]), ("NEEDS_HUMAN", "contract_term_needs_review"))

    def test_plain_wording_is_resolved_when_no_model_is_configured(self):
        state = run(PLAIN)
        self.assertEqual((state["outcome"], state["proposal"]["action"]), ("REVIEW", Action.SHORT_PAY.value))
        self.assertEqual(amount(state), (self.total * Decimal("0.98")).quantize(Decimal("0.01")))
        self.assertIn("2% credit", state["proposal"]["rationale"])
        self.assertIn("4 days late", state["proposal"]["rationale"])
        self.assertEqual(state["contract_terms"], {"grace_days": 3, "credit_pct": "2", "days_late": 4, "source": "patterns"})

    def test_other_wording_goes_to_the_model_and_code_sets_the_amount(self):
        state = run(UNUSUAL, lambda text, *, case_id: TermReading("more than 3 days", "2%"))
        self.assertEqual(state["outcome"], "REVIEW")
        self.assertEqual(state["term_reading"]["days_quote"], "more than 3 days")
        self.assertEqual(state["contract_terms"]["source"], "model")
        self.assertEqual(amount(state), (self.total * Decimal("0.98")).quantize(Decimal("0.01")))

    def test_other_wording_without_a_model_goes_to_a_person(self):
        state = run(UNUSUAL)
        self.assertEqual((state["outcome"], state["reason"]), ("NEEDS_HUMAN", "contract_term_needs_review"))

    def test_an_unsupported_or_missing_model_reading_goes_to_a_person(self):
        for reading in (None, TermReading("more than 3 days", "9%"), TermReading("more than 30 days", "2%")):
            with self.subTest(reading=reading):
                state = run(UNUSUAL, lambda text, *, case_id, reading=reading: reading)
                self.assertEqual((state["outcome"], state["reason"]), ("NEEDS_HUMAN", "contract_term_needs_review"))

        def unavailable(text, *, case_id):
            raise ReaderUnavailable("offline")

        for text in (PLAIN, UNUSUAL):
            self.assertEqual(run(text, unavailable)["reason"], "contract_reading_unavailable")

    def test_no_credit_is_proposed_inside_the_grace_period(self):
        state = run(PLAIN.replace("more than 3", "more than 4"))
        self.assertEqual((state["outcome"], state["reason"]), ("NEEDS_HUMAN", "no_credit_due_under_contract"))

    def test_quarantined_terms_block_the_credit(self):
        self.assertEqual(run(PLAIN, quarantined=("CT-X §3.1",))["outcome"], "NEEDS_HUMAN")

    def test_a_stored_reading_applies_only_to_the_clause_it_was_taken_from(self):
        state = run(UNUSUAL, lambda text, *, case_id: TermReading("more than 3 days", "2%"))
        stored = {**state["term_reading"], "document_sha256": "0" * 64}
        self.assertEqual(approved_amounts(LATE.snapshot, restore_evidence(state["evidence"]),
                                          state["proposal"]["clause_ids"], stored), {})

    def test_the_guard_still_rejects_an_untrusted_proposal(self):
        state = run(PLAIN, propose=lambda evidence: ProposalInput(action=Action.RELEASE, rationale="Pay in full now.",
                                                                 clause_ids=["OTHER §1.1"]))
        self.assertEqual((state["outcome"], state["reason"]), ("NEEDS_HUMAN", "guard_rejected_proposal"))


if __name__ == "__main__":
    unittest.main()
