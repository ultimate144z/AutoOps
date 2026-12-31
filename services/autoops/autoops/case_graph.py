"""Checkpointed review preparation with a side-effect-free approval interrupt."""

from __future__ import annotations

import hashlib
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import NotRequired, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from pydantic import BaseModel, ConfigDict, Field

from .contract_ingest import SourceSpan
from .erp_client import ErpMatchSnapshot
from .matcher import match
from .policy_store import PolicyHit, PolicySearch
from .review_policy import (ESCALATE_ONLY, POLICY_FINDINGS, WRITE_ACTIONS, Action, Proposal, ReviewPolicy,
                            ReviewPolicyError, guard_proposal)
from .late_terms import TermReading, read_template
from .settlements import approved_amounts, clause_terms, late_delivery, late_delivery_amounts
from .telemetry import trace
from .term_reader import ReaderUnavailable


GRAPH_VERSION = 2
STATE_SCHEMA_VERSION = 2


class ProposalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Action
    rationale: str = Field(min_length=1, max_length=1000)
    clause_ids: list[str] = Field(default_factory=list, max_length=5)
    amount_ref: str | None = None
    vendor_draft: str | None = Field(default=None, max_length=2000)

    def proposal(self) -> Proposal:
        return Proposal(self.action, self.rationale, tuple(self.clause_ids), self.amount_ref, self.vendor_draft)


class ReviewResume(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outcome: str = Field(pattern=r"^(EXECUTING|CLOSED|NEEDS_REVIEW)$")


class CaseState(TypedDict):
    case_id: str
    invoice_id: str
    as_of: str
    graph_version: int
    state_schema_version: int
    summary: NotRequired[dict]
    evidence: NotRequired[dict]
    proposal: NotRequired[dict]
    investigation: NotRequired[dict]
    term_reading: NotRequired[dict]
    contract_terms: NotRequired[dict]
    route: NotRequired[str]
    outcome: NotRequired[str]
    reviewed_hash: NotRequired[str]
    reason: NotRequired[str]


class SnapshotChanged(ValueError):
    """Evidence changed while the case was being prepared or reviewed."""


def retrieval_query(summary: dict) -> str:
    terms = {"E10": "tax freight reimbursement individual charges", "E11": "late delivery service credits overdue receipts",
             "E12": "amended price per unit", "E13": "early payment discount", "E15": "credit memo for rejected goods"}
    topics = [terms[kind] for kind in summary["exception_types"] if kind in terms]
    return "Find the applicable invoice terms for " + ", ".join(topics or ["contract exceptions and payment"])


def encode_evidence(evidence: PolicySearch) -> dict:
    return {
        "vendor_id": evidence.vendor_id, "as_of": evidence.as_of.isoformat(),
        "quarantined": list(evidence.quarantined_clause_ids),
        "hits": [{"id": hit.clause_id, "document": hit.doc_id, "version": hit.version,
                  "effective_from": hit.effective_from.isoformat(), "sha256": hit.document_sha256,
                  "text": hit.text, "page": hit.span.page, "bounds": list(hit.span.bounds),
                  "distance": hit.cosine_distance} for hit in evidence.hits],
    }


def restore_evidence(value: dict | None) -> PolicySearch | None:
    if value is None:
        return None
    return PolicySearch(
        value["vendor_id"], date.fromisoformat(value["as_of"]),
        tuple(PolicyHit(hit["id"], hit["document"], hit["version"], date.fromisoformat(hit["effective_from"]),
                        hit["sha256"], hit["text"], SourceSpan(hit["page"], tuple(hit["bounds"])), hit["distance"])
              for hit in value["hits"]), tuple(value["quarantined"]),
    )


def verify_snapshot(summary: dict, value: ErpMatchSnapshot) -> None:
    if (summary["invoice_version"], summary["ledger_version"], summary["vendor_id"]) != (
        value.invoice_version, value.ledger_version, value.invoice.vendor_id,
    ):
        raise SnapshotChanged("ERP evidence changed. Review the refreshed case.")


@dataclass(frozen=True)
class WorkflowInputs:
    snapshot: Callable[[str, date], ErpMatchSnapshot]
    policy: ReviewPolicy
    retrieve: Callable[[str, date, str], PolicySearch] | None = None
    propose: Callable[[dict], ProposalInput] | None = None
    investigate: Callable[[str, str, str, date], dict] | None = None
    # A second reader for contract terms. It selects wording and can stop a proposal. It never supplies a number.
    read_terms: Callable[..., TermReading | None] | None = None


def build_case_graph(checkpointer, inputs: WorkflowInputs):
    def run_match(state: CaseState) -> dict:
        snapshot = inputs.snapshot(state["invoice_id"], date.fromisoformat(state["as_of"]))
        invoice = snapshot.invoice
        result = match(invoice, snapshot.context)
        kinds = set(result.exception_types)
        summary = {
            "vendor_id": invoice.vendor_id, "invoice_version": snapshot.invoice_version,
            "ledger_version": snapshot.ledger_version, "currency": invoice.currency,
            "total": format(invoice.total, ".2f"), "calculated_total": format(result.reconciled_total, ".2f"),
            "exception_types": [kind.value for kind in result.exception_types],
            "findings": [item.reason for item in result.findings],
            "lines": [{"po": line.reference.purchase_order_id, "line": line.reference.line_id,
                       "ordered": str(line.ordered_quantity), "received": str(line.received_quantity),
                       "billed": str(line.invoiced_quantity), "available": str(line.available_quantity),
                       "price_variances_pct": [None if v is None else str(v) for v in line.price_variance_pct]}
                      for line in result.lines[:50]],
        }
        if snapshot.invoice_status not in {"PENDING", "HELD"}:
            return {"summary": summary, "route": "escalate", "reason": "invoice_already_resolved"}
        if ESCALATE_ONLY.intersection(kinds):
            return {"summary": summary, "route": "escalate", "reason": "requires_specialist_review"}
        if result.auto_release and snapshot.invoice_status == "PENDING" and invoice.currency == "USD":
            return {"summary": summary, "route": "auto_release"}
        if POLICY_FINDINGS.intersection(kinds) or result.requires_note_review:
            return {"summary": summary, "route": "retrieve_policy"}
        action = Action.HOLD if kinds else Action.RELEASE
        return {"summary": summary, "route": "policy_guard", "proposal": ProposalInput(
            action=action, rationale="Review the matching evidence and confirm the proposed action.",
        ).model_dump(mode="json")}

    def retrieve_policy(state: CaseState) -> dict:
        if inputs.retrieve is None:
            return {"route": "escalate", "reason": "contract_retrieval_unavailable"}
        summary = state["summary"]
        question = retrieval_query(summary)
        evidence = inputs.retrieve(summary["vendor_id"], date.fromisoformat(state["as_of"]), question)
        evidence_fingerprint = hashlib.sha256("\n".join(f"{row.clause_id}:{row.document_sha256}" for row in evidence.hits).encode()).hexdigest()
        trace("contract_retrieval", state["case_id"], clause_count=len(evidence.hits),
              quarantine_count=len(evidence.quarantined_clause_ids), evidence_sha256=evidence_fingerprint)
        return {"evidence": encode_evidence(evidence), "route": "investigate"}

    def investigate(state: CaseState) -> dict:
        if inputs.investigate is None:
            return {"route": "read_terms"}
        try:
            history = inputs.investigate(state["case_id"], state["summary"]["vendor_id"], state["invoice_id"],
                                         date.fromisoformat(state["as_of"]))
        except (OSError, ValueError):
            return {"route": "escalate", "reason": "case_investigation_unavailable"}
        return {"investigation": history, "route": "read_terms"}

    def read_terms(state: CaseState) -> dict:
        snapshot = inputs.snapshot(state["invoice_id"], date.fromisoformat(state["as_of"]))
        verify_snapshot(state["summary"], snapshot)
        delivery = late_delivery(snapshot, restore_evidence(state["evidence"]))
        if delivery is None or inputs.read_terms is None or read_template(delivery.clause.text) is not None:
            return {"route": "propose"}
        # The model reads every other clause, including those the patterns can read, so that it can stop a wrong reading.
        try:
            reading = inputs.read_terms(delivery.clause.text, case_id=state["case_id"])
        except ReaderUnavailable:
            return {"route": "escalate", "reason": "contract_reading_unavailable"}
        if reading is None:
            return {"route": "escalate", "reason": "contract_term_needs_review"}
        return {"route": "propose", "term_reading": {
            "clause_id": delivery.clause.clause_id, "document_sha256": delivery.clause.document_sha256,
            "days_quote": reading.days_quote, "percent_quote": reading.percent_quote}}

    def propose(state: CaseState) -> dict:
        snapshot = inputs.snapshot(state["invoice_id"], date.fromisoformat(state["as_of"]))
        verify_snapshot(state["summary"], snapshot)
        evidence, reading = restore_evidence(state["evidence"]), state.get("term_reading")
        computed = late_delivery_amounts(snapshot, evidence, reading)
        if inputs.propose is not None:
            return _outside_proposal(inputs.propose, state, snapshot, computed)
        delivery = late_delivery(snapshot, evidence)
        if delivery is None:
            return {"route": "escalate", "reason": "requires_contract_review"}
        terms, source = clause_terms(delivery.clause, reading)
        if terms is None:
            return {"route": "escalate", "reason": "contract_term_needs_review"}
        shown = {"grace_days": terms.grace_days, "credit_pct": f"{terms.credit_pct.normalize():f}", "days_late": delivery.days_late,
                 "source": source}
        if not computed:
            partly_late = delivery.last_days_late > terms.grace_days
            return {"route": "escalate", "contract_terms": shown,
                    "reason": "mixed_receipts_need_review" if partly_late else "no_credit_due_under_contract"}
        rationale = (f"The contract gives a {terms.credit_pct.normalize():f}% credit when goods are more than "
                     f"{terms.grace_days} days late. These goods were {delivery.days_late} days late.")
        return {"route": "policy_guard", "contract_terms": shown, "proposal": ProposalInput(
            action=Action.SHORT_PAY, rationale=rationale, clause_ids=[delivery.clause.clause_id], amount_ref="late_payment",
        ).model_dump(mode="json")}

    def _outside_proposal(propose: Callable[[dict], ProposalInput], state: CaseState, snapshot: ErpMatchSnapshot, computed: dict) -> dict:
        note = "".join(char for char in unicodedata.normalize("NFKC", snapshot.invoice.note)
                       if unicodedata.category(char)[0] != "C")[:1000]
        options = {key: {"action": value.action.value, "clause_id": clause} for key, (value, clause) in computed.items()}
        try:
            proposal = propose({"summary": state["summary"], "as_of": state["as_of"],
                                "note": note, "contracts": state["evidence"],
                                "investigation": state.get("investigation", {}), "computed_amount_refs": options})
            proposal.proposal()
        except ValueError:
            return {"route": "escalate", "reason": "proposal_unavailable"}
        return {"proposal": proposal.model_dump(mode="json"), "route": "policy_guard"}

    def policy_guard(state: CaseState) -> dict:
        snapshot = inputs.snapshot(state["invoice_id"], date.fromisoformat(state["as_of"]))
        verify_snapshot(state["summary"], snapshot)
        proposal = ProposalInput.model_validate(state["proposal"]).proposal()
        evidence = restore_evidence(state.get("evidence"))
        try:
            guarded = guard_proposal(case_id=state["case_id"], snapshot=snapshot, proposal=proposal,
                                     policy=inputs.policy, evidence=evidence,
                                     computed=approved_amounts(snapshot, evidence, proposal.clause_ids, state.get("term_reading")))
        except ReviewPolicyError:
            return {"route": "escalate", "reason": "guard_rejected_proposal"}
        if proposal.action in WRITE_ACTIONS:
            return {"route": "await_approval", "outcome": "REVIEW", "reviewed_hash": guarded.payload_hash}
        if proposal.action == Action.CLARIFY:
            return {"route": "close_draft", "outcome": "DRAFT_READY"}
        return {"route": "escalate", "reason": "escalated_for_review"}

    def await_approval(state: CaseState) -> dict:
        review = interrupt({"case_id": state["case_id"]}, response_schema=ReviewResume)
        return {"outcome": review.outcome}

    graph = StateGraph(CaseState)

    def timed(node):
        def run(state: CaseState):
            started = time.perf_counter()
            value = node(state)
            trace("workflow_node", state["case_id"], node=node.__name__, outcome=value.get("outcome", value.get("route")),
                  elapsed_ms=round((time.perf_counter()-started)*1000, 3))
            return value
        return run

    for node in (run_match, retrieve_policy, investigate, read_terms, propose, policy_guard, await_approval):
        graph.add_node(node.__name__, node if node is await_approval else timed(node))
    graph.add_node("auto_release", lambda state: {"outcome": "AUTO_RELEASE"})
    graph.add_node("escalate", lambda state: {"outcome": "NEEDS_HUMAN"})
    graph.add_node("close_draft", lambda state: {})
    graph.add_edge(START, "run_match")
    for source, choices in {
        "run_match": ("auto_release", "escalate", "retrieve_policy", "policy_guard"),
        "retrieve_policy": ("investigate", "escalate"), "investigate": ("read_terms", "escalate"),
        "read_terms": ("propose", "escalate"),
        "propose": ("policy_guard", "escalate"),
        "policy_guard": ("await_approval", "escalate", "close_draft"),
    }.items():
        graph.add_conditional_edges(source, lambda state: state["route"], {choice: choice for choice in choices})
    for final in ("auto_release", "escalate", "close_draft", "await_approval"):
        graph.add_edge(final, END)
    return graph.compile(checkpointer=checkpointer)
