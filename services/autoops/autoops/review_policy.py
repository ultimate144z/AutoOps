"""Check proposed resolutions before they can reach a human approval step."""

from __future__ import annotations

import hashlib
import hmac
import json
import unicodedata
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING

from .domain import MatchingPolicy, validate_currency, validate_date, validate_decimal, validate_identifier
from .erp_client import ErpMatchSnapshot
from .matcher import ExceptionType, match

if TYPE_CHECKING:
    from .policy_store import PolicySearch


class Action(StrEnum):
    RELEASE = "RELEASE_FOR_PAYMENT"
    HOLD = "HOLD_INVOICE"
    SHORT_PAY = "SHORT_PAY"
    CREDIT_MEMO = "REQUEST_CREDIT_MEMO"
    CLARIFY = "REQUEST_VENDOR_CLARIFICATION"
    ESCALATE = "ESCALATE_TO_HUMAN"
    REJECT = "REJECT_INVOICE"


class Role(StrEnum):
    AP_CLERK = "AP_CLERK"
    AP_MANAGER = "AP_MANAGER"
    CONTROLLER = "CONTROLLER"
    AUDITOR = "AUDITOR"
    DEMO_VIEWER = "DEMO_VIEWER"


WRITE_ACTIONS = frozenset({Action.RELEASE, Action.HOLD, Action.SHORT_PAY, Action.CREDIT_MEMO, Action.REJECT})
COMPUTED_ACTIONS = frozenset({Action.SHORT_PAY, Action.CREDIT_MEMO})
APPROVER_ROLES = (Role.AP_CLERK, Role.AP_MANAGER, Role.CONTROLLER)
ESCALATE_ONLY = frozenset({ExceptionType.BANK_DETAILS, ExceptionType.AMBIGUOUS_NOTE})
POLICY_FINDINGS = frozenset({ExceptionType.RECONCILIATION, ExceptionType.LATE_DELIVERY, ExceptionType.CONTRACT_AMENDMENT,
                             ExceptionType.EARLY_PAYMENT, ExceptionType.REJECTED_GOODS})


class ReviewPolicyError(ValueError):
    """A proposal or approval violates deterministic review policy."""


def _review_text(value: str, maximum: int) -> None:
    if (
        not isinstance(value, str) or not value.strip() or len(value) > maximum
        or any(unicodedata.category(char) in {"Cc", "Cf", "Cs"} and char != "\n" for char in value)
    ):
        raise ReviewPolicyError("Review text is empty, too long, or contains unsupported controls")


@dataclass(frozen=True)
class Proposal:
    action: Action
    rationale: str
    clause_ids: tuple[str, ...] = ()
    amount_ref: str | None = None
    vendor_draft: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.action, Action):
            raise ReviewPolicyError("Unknown action")
        _review_text(self.rationale, 1000)
        if (not isinstance(self.clause_ids, tuple) or len(self.clause_ids) > 5
                or any(not isinstance(value, str) or not 1 <= len(value) <= 100 or not value.isprintable()
                       for value in self.clause_ids)
                or len(set(self.clause_ids)) != len(self.clause_ids)):
            raise ReviewPolicyError("Invalid clause references")
        if self.amount_ref is not None:
            validate_identifier(self.amount_ref, "Computed amount reference")
        if (self.action in COMPUTED_ACTIONS) != (self.amount_ref is not None):
            raise ReviewPolicyError("Only short-pay and credit-memo proposals take a computed amount reference")
        if self.vendor_draft is not None:
            if self.action not in {Action.CLARIFY, Action.CREDIT_MEMO}:
                raise ReviewPolicyError("This action cannot contain a vendor draft")
            _review_text(self.vendor_draft, 2000)


@dataclass(frozen=True)
class ComputedAmount:
    """A trusted calculator's amount for one action and ERP snapshot."""

    action: Action
    amount: Decimal
    currency: str
    invoice_id: str
    ledger_version: int
    invoice_version: int
    as_of: date

    def __post_init__(self) -> None:
        if self.action not in COMPUTED_ACTIONS:
            raise ReviewPolicyError("An amount reference must be scoped to one computed action")
        validate_identifier(self.invoice_id, "Invoice ID")
        validate_currency(self.currency)
        validate_decimal(self.amount, "computed amount", scale=2, positive=True)
        validate_date(self.as_of, "Computed amount assessment date")


@dataclass(frozen=True)
class ApprovalRule:
    maximum_usd: Decimal | None
    actions: frozenset[Action]


@dataclass(frozen=True)
class ReviewPolicy:
    allowed: Mapping[ExceptionType, frozenset[Action]]
    approvals: Mapping[Role, ApprovalRule]

    def approvers(self, action: Action, currency: str, invoice_total: Decimal) -> tuple[Role, ...]:
        def within_limit(maximum: Decimal | None) -> bool:
            return maximum is None or (currency == "USD" and invoice_total <= maximum)

        return tuple(role for role in APPROVER_ROLES if action in self.approvals[role].actions
                     and within_limit(self.approvals[role].maximum_usd))


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ReviewPolicyError("Duplicate review policy key")
    return result


def _actions(values: object) -> frozenset[Action]:
    if not isinstance(values, list) or not values or any(not isinstance(value, str) for value in values):
        raise ReviewPolicyError("Policy actions must be a nonempty array of action names")
    actions = frozenset(Action(value) for value in values)
    if len(actions) != len(values):
        raise ReviewPolicyError("Duplicate policy action")
    return actions


def load_review_policy(directory: Path) -> ReviewPolicy:
    """Read the checked-in policy files using the JSON subset of YAML."""
    allowed_data = json.loads((directory / "allowed_actions.yaml").read_text(encoding="utf-8"),
                              object_pairs_hook=_unique_object)
    matrix = json.loads((directory / "approval_matrix.yaml").read_text(encoding="utf-8"),
                       object_pairs_hook=_unique_object)
    if (not isinstance(allowed_data, dict) or allowed_data.keys() != {kind.value for kind in ExceptionType}
            or not isinstance(matrix, dict) or matrix.keys() != {role.value for role in APPROVER_ROLES}):
        raise ReviewPolicyError("Review policy requires every exception and each write approver role")
    allowed = {ExceptionType(kind): _actions(actions) for kind, actions in allowed_data.items()}
    if any(Action.ESCALATE not in actions for actions in allowed.values()):
        raise ReviewPolicyError("Every exception must permit escalation")
    if any(allowed[kind] != {Action.ESCALATE} for kind in ESCALATE_ONLY):
        raise ReviewPolicyError("Fraud-sensitive and off-system claims must escalate")

    approval_rules = {}
    for role, rule in matrix.items():
        if not isinstance(rule, dict) or rule.keys() != {"max_amount", "actions"}:
            raise ReviewPolicyError("Invalid approval rule")
        actions = _actions(rule["actions"])
        if actions - WRITE_ACTIONS:
            raise ReviewPolicyError("Approval rules only apply to ERP writes")
        maximum = rule["max_amount"]
        if isinstance(maximum, str):
            maximum = Decimal(maximum)
            validate_decimal(maximum, "approval limit", scale=2, positive=True)
        elif role != Role.CONTROLLER or maximum is not None:
            raise ReviewPolicyError("Only the controller may have an uncapped limit")
        approval_rules[Role(role)] = ApprovalRule(maximum, actions)
    return ReviewPolicy(MappingProxyType(allowed), MappingProxyType(approval_rules))


@dataclass(frozen=True)
class GuardedResolution:
    case_id: str
    invoice_id: str
    vendor_id: str
    review_revision: int
    invoice_version: int
    ledger_version: int
    as_of: date
    currency: str
    invoice_total: Decimal
    proposal: Proposal
    amount: Decimal | None
    citations: tuple[tuple[str, str], ...]
    editor_id: str | None
    eligible_approvers: tuple[Role, ...]

    @property
    def payload_hash(self) -> str:
        payload = {
            "schema": 1, "case_id": self.case_id, "invoice_id": self.invoice_id, "vendor_id": self.vendor_id,
            "review_revision": self.review_revision,
            "invoice_version": self.invoice_version, "ledger_version": self.ledger_version, "as_of": self.as_of.isoformat(),
            "currency": self.currency, "invoice_total": format(self.invoice_total, ".2f"),
            "proposal": asdict(self.proposal), "amount": None if self.amount is None else format(self.amount, ".2f"),
            "citations": self.citations, "editor_id": self.editor_id, "eligible_approvers": self.eligible_approvers,
        }
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
        return hashlib.sha256(raw).hexdigest()


def guard_proposal(
    *, case_id: str, snapshot: ErpMatchSnapshot, proposal: Proposal, policy: ReviewPolicy,
    evidence: PolicySearch | None = None, computed: Mapping[str, ComputedAmount] | None = None,
    editor_id: str | None = None, review_revision: int = 1, matching_policy: MatchingPolicy = MatchingPolicy(),
) -> GuardedResolution:
    validate_identifier(case_id, "Case ID")
    if editor_id is not None:
        validate_identifier(editor_id, "Editor ID")
    if type(review_revision) is not int or not 1 <= review_revision < 2**31:
        raise ReviewPolicyError("Invalid review revision")
    invoice = snapshot.invoice
    findings = match(invoice, snapshot.context, matching_policy).exception_types
    action = proposal.action
    if action != Action.ESCALATE and ESCALATE_ONLY.intersection(findings):
        raise ReviewPolicyError("Fraud-sensitive or off-system claims require escalation")
    if any(action not in policy.allowed[kind] for kind in findings):
        raise ReviewPolicyError("Action is forbidden for an active exception")
    if not findings and action not in {Action.RELEASE, Action.HOLD, Action.ESCALATE}:
        raise ReviewPolicyError("This action requires a matching exception")
    if action in WRITE_ACTIONS and (
        snapshot.invoice_status not in {"PENDING", "HELD"}
        or (action == Action.HOLD and snapshot.invoice_status == "HELD")
    ):
        raise ReviewPolicyError("ERP invoice is not eligible for review writes")
    if evidence is not None and (evidence.vendor_id, evidence.as_of) != (invoice.vendor_id, snapshot.context.as_of):
        raise ReviewPolicyError("Clause evidence belongs to a different vendor or date")
    available = {hit.clause_id: hit.document_sha256 for hit in evidence.hits} if evidence is not None else {}
    if any(clause not in available for clause in proposal.clause_ids):
        raise ReviewPolicyError("Proposal cites a clause outside the retrieved evidence")
    if action in COMPUTED_ACTIONS | {Action.RELEASE} and POLICY_FINDINGS.intersection(findings):
        if not proposal.clause_ids or (evidence is not None and evidence.quarantined_clause_ids):
            raise ReviewPolicyError("Financial resolution requires available contract evidence")

    amount = None
    if action == Action.RELEASE:
        amount = invoice.total
    elif proposal.amount_ref is not None:
        value = computed.get(proposal.amount_ref) if computed is not None else None
        if value is None or (
            (value.action, value.currency, value.invoice_id, value.ledger_version, value.invoice_version, value.as_of)
            != (action, invoice.currency, invoice.invoice_id, snapshot.ledger_version, snapshot.invoice_version,
                snapshot.context.as_of)
        ):
            raise ReviewPolicyError("Computed amount does not match the action and snapshot")
        if value.amount > invoice.total or (action == Action.SHORT_PAY and value.amount == invoice.total):
            raise ReviewPolicyError("Computed amount is outside the approved invoice bounds")
        amount = value.amount
    eligible = policy.approvers(action, invoice.currency, invoice.total)
    if action in WRITE_ACTIONS and not eligible:
        raise ReviewPolicyError("No role can approve this write")
    return GuardedResolution(
        case_id, invoice.invoice_id, invoice.vendor_id, review_revision, snapshot.invoice_version, snapshot.ledger_version,
        snapshot.context.as_of, invoice.currency, invoice.total, proposal, amount,
        tuple((clause, available[clause]) for clause in proposal.clause_ids), editor_id, eligible,
    )


def verify_human_review(
    resolution: GuardedResolution, *, actor_id: str, role: Role, reviewed_hash: str, latest: ErpMatchSnapshot,
) -> None:
    """Validate the authenticated actor and exact reviewed payload against a fresh ERP snapshot."""
    validate_identifier(actor_id, "Approver ID")
    if not isinstance(role, Role) or role not in resolution.eligible_approvers or actor_id == resolution.editor_id:
        raise ReviewPolicyError("Approver lacks authority or edited this proposal")
    if not isinstance(reviewed_hash, str) or not reviewed_hash.isascii() or not hmac.compare_digest(
        reviewed_hash, resolution.payload_hash,
    ):
        raise ReviewPolicyError("The reviewed payload changed")
    if (latest.invoice.invoice_id, latest.invoice.vendor_id, latest.invoice_version, latest.ledger_version,
        latest.context.as_of, latest.invoice.currency, latest.invoice.total) != (
        resolution.invoice_id, resolution.vendor_id, resolution.invoice_version, resolution.ledger_version,
        resolution.as_of, resolution.currency, resolution.invoice_total,
    ) or latest.invoice_status not in {"PENDING", "HELD"}:
        raise ReviewPolicyError("ERP state changed after review")
