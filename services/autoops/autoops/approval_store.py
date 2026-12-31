"""Persist one reviewed ERP intent while atomically consuming its approval grant."""

from __future__ import annotations

import hashlib
import time

from psycopg import Connection, errors

from .approval_tokens import ApprovalSigner
from .erp_client import ErpMatchSnapshot
from .domain import MatchingPolicy, validate_identifier
from .matcher import match
from .review_policy import Action, GuardedResolution, ReviewPolicyError, WRITE_ACTIONS


class ApprovalConflict(ReviewPolicyError):
    """A case changed, a grant was already consumed, or another case owns the invoice."""


def enqueue_clean_release(
    connection: Connection, *, case_id: str, snapshot: ErpMatchSnapshot,
    matching_policy: MatchingPolicy = MatchingPolicy(),
) -> str:
    """Queue a clean, policy-limited release using only deterministic ERP inputs."""
    validate_identifier(case_id, "Case ID")
    invoice = snapshot.invoice
    if snapshot.invoice_status != "PENDING" or invoice.currency != "USD" or not match(
        invoice, snapshot.context, matching_policy,
    ).auto_release:
        raise ReviewPolicyError("The invoice is outside the automatic-release policy")
    payload = "|".join((case_id, invoice.invoice_id, invoice.vendor_id, invoice.currency, format(invoice.total, ".2f"),
                        str(snapshot.invoice_version), str(snapshot.ledger_version), snapshot.context.as_of.isoformat()))
    digest = hashlib.sha256(payload.encode("ascii")).hexdigest()
    action = Action.RELEASE.value
    key = hashlib.sha256(f"{case_id}|{action}|{digest}".encode("ascii")).hexdigest()
    with connection.transaction():
        connection.execute(
            """INSERT INTO autoops.review_case
               (case_id, invoice_id, reviewed_hash, review_revision, editor_ids, status)
               VALUES (%s, %s, %s, 1, '{}', 'EXECUTING')""", (case_id, invoice.invoice_id, digest),
        )
        connection.execute(
            """INSERT INTO autoops.outbox
               (idempotency_key, case_id, invoice_id, approver_role, payload_hash, action, amount,
                ledger_version, invoice_version)
               VALUES (%s, %s, %s, 'SYSTEM', %s, %s, %s, %s, %s)""",
            (key, case_id, invoice.invoice_id, digest, action, invoice.total, snapshot.ledger_version, snapshot.invoice_version),
        )
    return key


def stage_review(connection: Connection, resolution: GuardedResolution, *, previous_hash: str | None = None) -> None:
    """Open a case or replace a still-pending review using the prior payload hash."""
    if resolution.proposal.action not in WRITE_ACTIONS or not resolution.eligible_approvers:
        raise ReviewPolicyError("Only guarded writes require an approval record")
    try:
        with connection.transaction():
            if previous_hash is None:
                if resolution.review_revision != 1:
                    raise ApprovalConflict("A new review must start at revision one")
                connection.execute(
                    """INSERT INTO autoops.review_case
                       (case_id, invoice_id, reviewed_hash, review_revision, editor_ids, status)
                       VALUES (%s, %s, %s, 1, %s, 'AWAITING_APPROVAL')""",
                    (resolution.case_id, resolution.invoice_id, resolution.payload_hash,
                     [resolution.editor_id] if resolution.editor_id is not None else []),
                )
            else:
                if resolution.editor_id is None:
                    raise ReviewPolicyError("A review edit requires an authenticated editor")
                updated = connection.execute(
                    """UPDATE autoops.review_case SET reviewed_hash = %s, review_revision = %s,
                               editor_ids = CASE WHEN %s = ANY(editor_ids) THEN editor_ids
                                                 ELSE array_append(editor_ids, %s::varchar) END
                       WHERE case_id = %s AND invoice_id = %s AND reviewed_hash = %s
                             AND review_revision = %s AND status = 'AWAITING_APPROVAL'""",
                    (resolution.payload_hash, resolution.review_revision, resolution.editor_id, resolution.editor_id,
                     resolution.case_id, resolution.invoice_id, previous_hash, resolution.review_revision - 1),
                )
                if updated.rowcount != 1:
                    raise ApprovalConflict("The pending review changed")
    except errors.UniqueViolation:
        raise ApprovalConflict("An approval case already exists for this invoice or case ID") from None


def enqueue_approved_action(
    connection: Connection, *, signer: ApprovalSigner, token: str,
    resolution: GuardedResolution, latest: ErpMatchSnapshot,
) -> str:
    """Use the exact reviewed state to create a single durable intent. ERP delivery is separate."""
    action = resolution.proposal.action
    if action not in WRITE_ACTIONS:
        raise ReviewPolicyError("The outbox only accepts guarded ERP writes")
    claims = signer.check(token, resolution, latest=latest, now=int(time.time()))
    key = hashlib.sha256(f"{claims.case_id}|{action.value}|{claims.payload_hash}".encode("ascii")).hexdigest()
    try:
        with connection.transaction():
            updated = connection.execute(
                """UPDATE autoops.review_case SET status = 'EXECUTING'
                   WHERE case_id = %s AND invoice_id = %s AND reviewed_hash = %s
                         AND review_revision = %s AND status = 'AWAITING_APPROVAL'
                         AND NOT (%s = ANY(editor_ids))""",
                (claims.case_id, resolution.invoice_id, claims.payload_hash, resolution.review_revision,
                 claims.approver_id),
            )
            if updated.rowcount != 1:
                raise ApprovalConflict("The approval is stale, was already consumed, or was submitted by an editor")
            queued = connection.execute(
                """INSERT INTO autoops.outbox
                   (idempotency_key, case_id, invoice_id, approval_nonce, approver_id, approver_role, payload_hash,
                    action, amount, ledger_version, invoice_version)
                   SELECT %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                   WHERE clock_timestamp() < to_timestamp(%s)""",
                (key, claims.case_id, resolution.invoice_id, claims.jti, claims.approver_id, claims.role.value,
                 claims.payload_hash, action.value, resolution.amount, latest.ledger_version, latest.invoice_version,
                 claims.exp),
            )
            if queued.rowcount != 1:
                raise ApprovalConflict("The approval expired before the outbox write")
    except errors.UniqueViolation:
        raise ApprovalConflict("The approval or execution intent already exists") from None
    return key
