"""Store reviewed contract evidence and rank only the terms effective for a vendor."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from psycopg import Connection
from psycopg.pq import TransactionStatus

from .contract_ingest import IngestionResult, SourceSpan
from .contract_policy import ContractClause, ContractPolicyError, select_effective_clauses
from .domain import validate_date, validate_identifier
from .embeddings import LocalEmbedder


@dataclass(frozen=True)
class PolicyHit:
    clause_id: str
    doc_id: str
    version: int
    effective_from: date
    document_sha256: str
    text: str
    span: SourceSpan
    cosine_distance: float


@dataclass(frozen=True)
class PolicySearch:
    vendor_id: str
    as_of: date
    hits: tuple[PolicyHit, ...]
    quarantined_clause_ids: tuple[str, ...]


def _require_idle(connection: Connection) -> None:
    if connection.info.transaction_status != TransactionStatus.IDLE:
        raise ValueError("Policy store requires a connection outside an existing transaction")


def replace_corpus(connection: Connection, corpus: Sequence[IngestionResult],
                   embedders: Sequence[LocalEmbedder]) -> None:
    """Publish one complete corpus after verification and embedding succeed."""
    _require_idle(connection)
    by_vendor: dict[str, list[ContractClause]] = defaultdict(list)
    clauses = []
    visible: list[ContractClause] = []
    digests = {embedder.model.model_digest for embedder in embedders}
    if not 1 <= len(corpus) <= 100 or not digests or len(digests) != len(embedders):
        raise ValueError("Contract publication requires a bounded corpus and distinct models")
    for document in corpus:
        for evidence in document.clauses:
            clause = evidence.clause
            span = evidence.span
            by_vendor[clause.vendor_id].append(clause)
            clauses.append((
                clause.vendor_id, clause.clause_id, clause.doc_id, clause.version, clause.effective_from,
                list(clause.supersedes), document.document.digest, clause.text,
                span.page if span else None, list(span.bounds) if span else None,
            ))
            if clause.text is not None:
                visible.append(clause)
    for vendor_id, versions in by_vendor.items():
        for effective_date in {clause.effective_from for clause in versions}:
            select_effective_clauses(versions, vendor_id=vendor_id, as_of=effective_date)
    if not visible:
        raise ContractPolicyError("The corpus has no reviewable clause text")

    texts = [clause.text for clause in visible if clause.text is not None]
    embeddings = [
        (clause.vendor_id, clause.clause_id, embedder.model.model_digest, json.dumps(vector, allow_nan=False))
        for embedder in embedders
        for clause, vector in zip(visible, embedder.passages(texts), strict=True)
    ]
    with connection.transaction(), connection.cursor() as cursor:
        cursor.execute("LOCK TABLE policy.contract_clause IN SHARE ROW EXCLUSIVE MODE")
        cursor.execute("DELETE FROM policy.contract_clause")
        with cursor.copy(
            """COPY policy.contract_clause
               (vendor_id, clause_id, doc_id, version, effective_from, supersedes, document_sha256, body, page, bounds)
               FROM STDIN""",
        ) as copy:
            for row in clauses:
                copy.write_row(row)
        with cursor.copy("COPY policy.clause_embedding (vendor_id, clause_id, model_sha256, embedding) FROM STDIN") as copy:
            for vector_row in embeddings:
                copy.write_row(vector_row)


def search_policy(connection: Connection, embedder: LocalEmbedder, *, vendor_id: str,
                  as_of: date, question: str, limit: int = 5) -> PolicySearch:
    """Apply the effective-date policy before an exact cosine-distance scan."""
    validate_identifier(vendor_id, "Vendor ID")
    validate_date(as_of, "Contract assessment date")
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError("Policy result limit must be 1 to 20")
    _require_idle(connection)
    vector = json.dumps(embedder.query(question), allow_nan=False)
    with connection.transaction(), connection.cursor() as cursor:
        cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        cursor.execute(
            """SELECT vendor_id, doc_id, version, effective_from, clause_id,
                      CASE WHEN body IS NOT NULL THEN 'available' END, supersedes
               FROM policy.contract_clause WHERE vendor_id = %s AND effective_from <= %s""",
            (vendor_id, as_of),
        )
        effective = select_effective_clauses(
            (ContractClause(row[0], row[1], row[2], row[3], row[4], row[5], tuple(row[6])) for row in cursor), vendor_id=vendor_id, as_of=as_of,
        )
        if not effective.available:
            return PolicySearch(vendor_id, as_of, (), effective.quarantined_clause_ids)
        cursor.execute(
            """SELECT c.clause_id, c.doc_id, c.version, c.effective_from, c.document_sha256,
                      c.body, c.page, c.bounds, e.embedding OPERATOR(policy.<=>) %s::policy.vector AS distance
               FROM policy.contract_clause AS c
               LEFT JOIN policy.clause_embedding AS e
                 ON c.vendor_id = e.vendor_id AND c.clause_id = e.clause_id AND e.model_sha256 = %s
               WHERE c.vendor_id = %s AND c.clause_id = ANY(%s)
               ORDER BY distance NULLS FIRST, c.clause_id COLLATE "C" LIMIT %s""",
            (vector, embedder.model.model_digest, vendor_id, [clause.clause_id for clause in effective.available], limit),
        )
        hits = []
        for clause_id, doc_id, version, starts, digest, body, page, bounds, distance in cursor:
            if distance is None:
                raise ContractPolicyError("The active model lacks an embedding for effective evidence")
            hits.append(PolicyHit(clause_id, doc_id, version, starts, digest, body, SourceSpan(page, tuple(bounds)), distance))
        return PolicySearch(vendor_id, as_of, tuple(hits), effective.quarantined_clause_ids)
