"""Case intake, guarded review commands, and recoverable graph reconciliation."""

from __future__ import annotations

import time
import logging
from collections.abc import Callable, Sequence
from contextlib import contextmanager
from datetime import date, datetime, timezone
from uuid import uuid4

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.types import Command
from psycopg import Connection, Error as DatabaseError
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .approval_store import ApprovalConflict, enqueue_approved_action, enqueue_clean_release, stage_review
from .approval_tokens import ApprovalSigner
from .case_graph import (GRAPH_VERSION, STATE_SCHEMA_VERSION, ProposalInput, SnapshotChanged, WorkflowInputs,
                         build_case_graph, restore_evidence, retrieval_query, verify_snapshot)
from .domain import validate_identifier
from .erp_client import ErpProtocolError
from .review_policy import APPROVER_ROLES, WRITE_ACTIONS, ReviewPolicyError, Role, guard_proposal
from .settlements import approved_amounts
from .telemetry import trace


class CaseMissing(LookupError):
    pass


LOGGER = logging.getLogger(__name__)


def utc_business_date() -> date:
    return datetime.now(timezone.utc).date()


class CaseChanged(ApprovalConflict):
    def __init__(self, new_case_id: str | None):
        super().__init__("ERP evidence changed. The old proposal has been closed for review.")
        self.new_case_id = new_case_id


_VIEW = """SELECT c.*, coalesce(r.status, c.status) AS current_status,
                 r.reviewed_hash, r.review_revision, r.editor_ids, o.erp_action_id, o.last_error
          FROM autoops.case_work AS c LEFT JOIN autoops.review_case AS r USING (case_id)
          LEFT JOIN autoops.outbox AS o USING (case_id)"""


class CaseService:
    def __init__(self, connect: Callable[[], Connection], checkpoint_dsn: str, inputs: WorkflowInputs,
                 signer: ApprovalSigner, business_date: Callable[[], date] = utc_business_date) -> None:
        self.connect = connect
        self.checkpoint_dsn = checkpoint_dsn
        self.inputs = inputs
        self.signer = signer
        self.business_date = business_date

    def setup_checkpoints(self) -> None:
        with PostgresSaver.from_conn_string(self.checkpoint_dsn) as saver:
            saver.setup()

    def get(self, case_id: str) -> dict:
        with self.connect() as db:
            return self._load(db, case_id)

    def list(self) -> list[dict]:
        with self.connect() as db, db.cursor(row_factory=dict_row) as cursor:
            cursor.execute(_VIEW + " ORDER BY c.submitted_at DESC, c.case_id DESC LIMIT 100")
            return cursor.fetchall()

    def events(self, case_id: str, after: int = 0) -> Sequence[tuple]:
        with self.connect() as db:
            return db.execute("""SELECT event_id, kind, occurred_at FROM autoops.case_event
                                 WHERE case_id=%s AND event_id>%s ORDER BY event_id LIMIT 100""",
                              (case_id, after)).fetchall()

    def submit(self, invoice_id: str, as_of: date, actor: str) -> str:
        validate_identifier(invoice_id, "Invoice ID")
        if as_of != self.business_date():
            raise ReviewPolicyError("New cases use the current configured business date")
        # Validate scope against the ERP before giving an intake a durable identifier.
        self.inputs.snapshot(invoice_id, as_of)
        with self.connect() as db, db.transaction():
            return self._intake(db, invoice_id, as_of, actor)

    @staticmethod
    def _intake(db: Connection, invoice_id: str, as_of: date, actor: str) -> str:
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 2710))", (invoice_id,))
        previous = db.execute(
            """SELECT c.case_id FROM autoops.case_work AS c LEFT JOIN autoops.review_case AS r USING (case_id)
               WHERE c.invoice_id=%s AND (c.status='PROCESSING' OR r.status IN ('AWAITING_APPROVAL','EXECUTING'))""",
            (invoice_id,),
        ).fetchone()
        if previous:
            return previous[0]
        case_id = "CASE-" + uuid4().hex
        db.execute("INSERT INTO autoops.case_work (case_id, invoice_id, as_of, created_by) VALUES (%s,%s,%s,%s)",
                   (case_id, invoice_id, as_of, actor))
        CaseService._event(db, case_id, "SUBMITTED", actor)
        return case_id

    @staticmethod
    def _load(db: Connection, case_id: str, *, lock: bool = False) -> dict:
        with db.cursor(row_factory=dict_row) as cursor:
            cursor.execute(_VIEW + " WHERE c.case_id=%s" + (" FOR UPDATE OF c" if lock else ""), (case_id,))
            value = cursor.fetchone()
        if value is None:
            raise CaseMissing(case_id)
        return value

    @staticmethod
    def _event(db: Connection, case_id: str, kind: str, actor: str | None = None) -> None:
        db.execute("INSERT INTO autoops.case_event (case_id,kind,actor_id) VALUES (%s,%s,%s)", (case_id, kind, actor))

    @contextmanager
    def _graph(self, case: dict):
        thread = f"{case['case_id']}:{case['graph_run']}"
        with PostgresSaver.from_conn_string(self.checkpoint_dsn) as saver:
            yield build_case_graph(saver, self.inputs), {"configurable": {"thread_id": thread}}

    def recover(self) -> None:
        with self.connect() as db:
            rows = db.execute("""SELECT c.case_id FROM autoops.case_work AS c LEFT JOIN autoops.review_case AS r USING (case_id)
                                 WHERE c.recover_after <= clock_timestamp() AND (c.status='PROCESSING'
                                    OR (c.status='REVIEW' AND r.status IN ('EXECUTING','CLOSED','NEEDS_REVIEW')
                                        AND NOT (c.record ? 'resumed')))
                                 ORDER BY c.submitted_at LIMIT 20""").fetchall()
        for (case_id,) in rows:
            try:
                self.advance(case_id)
            except Exception as error:
                log = LOGGER.warning if isinstance(error, (DatabaseError, ErpProtocolError)) else LOGGER.error
                log("Deferring case recovery", extra={"case_id": case_id})
                trace("case_recovery_deferred", case_id, failure=type(error).__name__)
                with self.connect() as db:
                    db.execute("UPDATE autoops.case_work SET recover_after=clock_timestamp()+interval '10 seconds' "
                               "WHERE case_id=%s", (case_id,))

    def advance(self, case_id: str) -> None:
        with self.connect() as db:
            # The session lock covers checkpoint IO without keeping a database transaction open during inference.
            locked = db.execute("SELECT pg_try_advisory_lock(hashtextextended(%s, 2711))", (case_id,)).fetchone()
            if locked is None or not locked[0]:
                return
            case = self._load(db, case_id)
            if case["status"] == "PROCESSING":
                self._prepare(db, case)
            elif case["status"] == "REVIEW" and case["current_status"] in {"EXECUTING", "CLOSED", "NEEDS_REVIEW"}:
                self._resume(db, case)

    def _prepare(self, db: Connection, case: dict) -> None:
        case_id = case["case_id"]
        if case["as_of"] != self.business_date():
            db.execute("UPDATE autoops.case_work SET as_of=%s,graph_run=graph_run+1 WHERE case_id=%s",
                       (self.business_date(), case_id))
            return
        try:
            with self._graph(case) as (graph, config):
                saved = graph.get_state(config)
                if not saved.values:
                    graph.invoke({"case_id": case_id, "invoice_id": case["invoice_id"], "as_of": case["as_of"].isoformat(),
                                  "graph_version": GRAPH_VERSION, "state_schema_version": STATE_SCHEMA_VERSION}, config)
                elif saved.next and not any(task.interrupts for task in saved.tasks):
                    graph.invoke(None, config)
                result = graph.get_state(config).values
            status = result["outcome"]
            record = {name: result[name] for name in
                      ("summary", "evidence", "term_reading", "contract_terms", "proposal", "reason") if name in result}
            snapshot = self.inputs.snapshot(case["invoice_id"], case["as_of"])
            verify_snapshot(record["summary"], snapshot)
            with db.transaction():
                if status == "REVIEW":
                    resolved = self._resolve(case, record, snapshot)
                    if resolved.payload_hash != result["reviewed_hash"]:
                        raise SnapshotChanged("A review policy changed during workflow preparation")
                    stage_review(db, resolved)
                    self._resolution_fields(record, resolved)
                if status == "AUTO_RELEASE":
                    enqueue_clean_release(db, case_id=case_id, snapshot=snapshot)
                    record["automatic"] = True
                    status = "REVIEW"
                    # The deterministic path has already reached the end of the graph.
                    record["resumed"] = True
                db.execute("UPDATE autoops.case_work SET status=%s,record=%s WHERE case_id=%s",
                           (status, Jsonb(record), case_id))
                self._event(db, case_id, "AUTO_RELEASE_QUEUED" if record.get("automatic") else status)
        except SnapshotChanged:
            with db.transaction():
                db.execute("UPDATE autoops.case_work SET graph_run=graph_run+1 WHERE case_id=%s", (case_id,))
                self._event(db, case_id, "REFRESH_REQUIRED")

    def _resume(self, db: Connection, case: dict) -> None:
        record = case["record"]
        if record.get("resumed"):
            return
        with self._graph(case) as (graph, config):
            saved = graph.get_state(config)
            if any(task.interrupts for task in saved.tasks):
                graph.invoke(Command(resume={"outcome": case["current_status"]}), config)
        db.execute("UPDATE autoops.case_work SET record=record || '{\"resumed\":true}'::jsonb WHERE case_id=%s",
                   (case["case_id"],))

    def _resolve(self, case: dict, record: dict, snapshot, *, revision: int = 1, editor: str | None = None):
        proposal = ProposalInput.model_validate(record["proposal"]).proposal()
        evidence = restore_evidence(record.get("evidence"))
        return guard_proposal(case_id=case["case_id"], snapshot=snapshot, policy=self.inputs.policy,
                              proposal=proposal, evidence=evidence,
                              computed=approved_amounts(snapshot, evidence, proposal.clause_ids, record.get("term_reading")),
                              editor_id=editor, review_revision=revision)

    @staticmethod
    def _resolution_fields(record: dict, resolved) -> None:
        record["amount"] = None if resolved.amount is None else format(resolved.amount, ".2f")
        record["eligible_roles"] = [role.value for role in resolved.eligible_approvers]
        record["editor"] = resolved.editor_id

    @staticmethod
    def _pending(case: dict, reviewed_hash: str) -> None:
        if case["current_status"] != "AWAITING_APPROVAL" or case["reviewed_hash"] != reviewed_hash:
            raise ApprovalConflict("This proposal has changed or has already been decided")

    def decide(self, case_id: str, reviewed_hash: str, *, actor: str, role: Role, approve: bool) -> None:
        if role not in APPROVER_ROLES:
            raise PermissionError("Review actions require an approver account")
        changed = False
        successor = None
        with self.connect() as db, db.transaction():
            case = self._load(db, case_id, lock=True)
            self._pending(case, reviewed_hash)
            record = case["record"]
            if role not in record["eligible_roles"] or actor in case["editor_ids"]:
                raise PermissionError("This account cannot decide the current proposal")
            if not approve:
                self._event(db, case_id, "REJECTED_BY_REVIEWER", actor)
                db.execute("UPDATE autoops.review_case SET status='NEEDS_REVIEW' WHERE case_id=%s", (case_id,))
                return
            current_date = self.business_date()
            snapshot = self.inputs.snapshot(case["invoice_id"], current_date)
            try:
                if case["as_of"] != current_date:
                    raise SnapshotChanged("The business date changed")
                verify_snapshot(record["summary"], snapshot)
                if self.inputs.retrieve is not None and record.get("proposal", {}).get("clause_ids"):
                    evidence = self.inputs.retrieve(snapshot.invoice.vendor_id, current_date, retrieval_query(record["summary"]))
                    prior = restore_evidence(record.get("evidence"))
                    cited = set(record["proposal"]["clause_ids"])
                    if (prior is None or evidence.quarantined_clause_ids or
                            {hit.clause_id: hit.document_sha256 for hit in evidence.hits if hit.clause_id in cited}
                            != {hit.clause_id: hit.document_sha256 for hit in prior.hits if hit.clause_id in cited}):
                        raise SnapshotChanged("The applicable policy evidence changed")
            except SnapshotChanged:
                changed = True
                db.execute("UPDATE autoops.review_case SET status='NEEDS_REVIEW' WHERE case_id=%s", (case_id,))
                if snapshot.invoice_status in {"PENDING", "HELD"}:
                    successor = self._intake(db, case["invoice_id"], current_date, actor)
                db.execute("UPDATE autoops.case_work SET record=record || %s WHERE case_id=%s",
                           (Jsonb({"reason": "erp_snapshot_changed", "successor_case_id": successor}), case_id))
                self._event(db, case_id, "ERP_SNAPSHOT_CHANGED", actor)
            else:
                resolved = self._resolve(case, record, snapshot, revision=case["review_revision"], editor=record["editor"])
                grant = self.signer.issue(resolved, actor_id=actor, role=role, reviewed_hash=reviewed_hash,
                                          latest=snapshot, now=int(time.time()))
                # A database trigger logs the status change, so the decision that caused it is logged first.
                self._event(db, case_id, "APPROVED_BY_REVIEWER", actor)
                enqueue_approved_action(db, signer=self.signer, token=grant, resolution=resolved, latest=snapshot)
        if not changed:
            trace("review_queued", case_id)
        if changed:
            raise CaseChanged(successor)

    def edit(self, case_id: str, reviewed_hash: str, proposal: ProposalInput, *, actor: str, role: Role) -> None:
        if role not in APPROVER_ROLES:
            raise PermissionError("Proposal edits require an approver account")
        with self.connect() as db, db.transaction():
            case = self._load(db, case_id, lock=True)
            self._pending(case, reviewed_hash)
            if case["as_of"] != self.business_date():
                raise SnapshotChanged("Review the case again using the current business date")
            record = case["record"]
            snapshot = self.inputs.snapshot(case["invoice_id"], case["as_of"])
            verify_snapshot(record["summary"], snapshot)
            record["proposal"] = proposal.model_dump(mode="json")
            resolved = self._resolve(case, record, snapshot, revision=case["review_revision"]+1, editor=actor)
            if resolved.proposal.action not in WRITE_ACTIONS:
                raise ReviewPolicyError("Proposal edits must keep the case in the review workflow")
            stage_review(db, resolved, previous_hash=reviewed_hash)
            self._resolution_fields(record, resolved)
            db.execute("UPDATE autoops.case_work SET record=%s WHERE case_id=%s", (Jsonb(record), case_id))
            self._event(db, case_id, "PROPOSAL_EDITED", actor)
