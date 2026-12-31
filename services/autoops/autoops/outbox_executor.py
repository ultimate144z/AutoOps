"""Lease queued approvals, deliver with stable keys, and persist verified results."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.pq import TransactionStatus

from .erp_executor import ApprovedErpAction, ErpExecutor, ExecutionError
from .review_policy import Action, Role
from .telemetry import trace


LEASE_SECONDS = 60


@dataclass(frozen=True)
class OutboxLease:
    case_id: str
    lease_token: UUID
    attempts: int
    action: ApprovedErpAction


def claim_action(connection: Connection) -> OutboxLease | None:
    if connection.info.transaction_status != TransactionStatus.IDLE:
        raise ValueError("The executor must claim an outbox job outside an existing transaction")
    token = uuid4()
    with connection.transaction():
        row = connection.execute(
            """WITH next_action AS (
                   SELECT idempotency_key FROM autoops.outbox
                   WHERE available_at <= clock_timestamp()
                     AND (status = 'PENDING' OR (status = 'DELIVERING' AND lease_ends_at <= clock_timestamp()))
                   ORDER BY available_at, created_at, idempotency_key
                   LIMIT 1 FOR UPDATE SKIP LOCKED
               )
               UPDATE autoops.outbox AS job
               SET status = 'DELIVERING', lease_token = %s,
                   lease_ends_at = clock_timestamp() + make_interval(secs => %s), attempts = attempts + 1
               FROM next_action WHERE job.idempotency_key = next_action.idempotency_key
               RETURNING job.case_id, job.attempts, job.idempotency_key, job.invoice_id, job.action, job.amount,
                         job.approver_id, job.approver_role, job.ledger_version, job.invoice_version""",
            (token, LEASE_SECONDS),
        ).fetchone()
        if row is None:
            return None
        case_id, attempts, key, invoice_id, action, amount, actor, role, ledger_version, invoice_version = row
        return OutboxLease(case_id, token, attempts, ApprovedErpAction(
            key, invoice_id, Action(action), amount, actor, role if role == "SYSTEM" else Role(role),
            ledger_version, invoice_version,
        ))


def _mark(connection: Connection, lease: OutboxLease, *, status: str, action_id: str | None = None,
          error: str | None = None, delay: int = 0) -> None:
    with connection.transaction():
        row = connection.execute(
            """UPDATE autoops.outbox SET status = %s, erp_action_id = %s, last_error = %s,
                      available_at = clock_timestamp() + make_interval(secs => %s),
                      lease_token = NULL, lease_ends_at = NULL
               WHERE idempotency_key = %s AND lease_token = %s AND status = 'DELIVERING'
                 AND lease_ends_at > clock_timestamp()
               RETURNING case_id""",
            (status, action_id, error, delay, lease.action.idempotency_key, lease.lease_token),
        ).fetchone()
        if row is None or status == "PENDING":
            return
        case_status = "CLOSED" if status == "DONE" else "NEEDS_REVIEW"
        updated = connection.execute(
            "UPDATE autoops.review_case SET status = %s WHERE case_id = %s AND status = 'EXECUTING'",
            (case_status, row[0]),
        )
        if updated.rowcount != 1:
            raise RuntimeError("The leased action does not belong to an executing case")


def deliver_once(connection: Connection, executor: ErpExecutor) -> bool:
    """Claim a job, release the database lock for ERP IO, then complete the lease."""
    lease = claim_action(connection)
    if lease is None:
        return False
    try:
        action_id = executor.deliver(lease.action)
    except ExecutionError as error:
        trace("erp_delivery_failure", lease.case_id, action=lease.action.action.value, failure=error.code, attempt=lease.attempts)
        if error.retryable:
            _mark(connection, lease, status="PENDING", error=error.code, delay=2 ** min(lease.attempts, 6))
        else:
            _mark(connection, lease, status="BLOCKED", error=error.code)
    else:
        _mark(connection, lease, status="DONE", action_id=action_id)
        trace("erp_action_verified", lease.case_id, action=lease.action.action.value, erp_action_id=action_id, attempt=lease.attempts)
    return True
