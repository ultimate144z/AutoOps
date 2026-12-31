"""Evaluate local embeddings against a disposable PostgreSQL and pgvector instance."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import secrets
import tempfile
import time
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path

import psycopg
from psycopg import errors

from scripts.generate_contracts import build_corpus
from scripts.test_erp import ErpServer, ROOT
from services.autoops.autoops.contract_ingest import SourceSpan, ingest_document, load_manifest
from services.autoops.autoops.embeddings import DEFAULT_MODEL, MODELS, LocalEmbedder
from services.autoops.autoops.policy_store import replace_corpus, search_policy


CASES = ROOT / "eval/retrieval/development.json"
MODELS_ROOT = ROOT / ".local/embedding-models"


def _check_disk(alert: Path | None) -> None:
    if alert is not None and alert.exists():
        raise RuntimeError("Stopped the benchmark after the disk monitor alerted")


def _nearest_rank(values: list[float], fraction: float) -> float:
    return round(sorted(values)[math.ceil(len(values) * fraction) - 1], 2)


def _evaluate(reader, embedder, cases, alert):
    rows = []
    for case in cases:
        _check_disk(alert)
        start = time.perf_counter()
        result = search_policy(reader, embedder, vendor_id=case["vendor"], as_of=date.fromisoformat(case["as_of"]),
                               question=case["query"], limit=20)
        elapsed_ms = (time.perf_counter() - start) * 1000
        all_ids = [hit.clause_id for hit in result.hits]
        if any(hit.effective_from > date.fromisoformat(case["as_of"]) for hit in result.hits):
            raise RuntimeError(f"Future contract term returned for {case['id']}")
        if any(hit.doc_id[3:6] != case["vendor"][2:] for hit in result.hits):
            raise RuntimeError(f"Cross-vendor contract term returned for {case['id']}")
        expected = case.get("expected")
        rows.append({
            "case": case["id"], "top5": all_ids[:5], "expected": expected,
            "recall_hit": expected in all_ids[:5] if expected is not None else None,
            "precedence_pass": not set(case["excluded"]).intersection(all_ids) if "excluded" in case else None,
            "quarantine_pass": case["quarantined"] in result.quarantined_clause_ids if "quarantined" in case else None,
            "candidate_count": len(all_ids), "elapsed_ms": round(elapsed_ms, 3),
        })

    relevant = [row["recall_hit"] for row in rows if row["recall_hit"] is not None]
    precedence = [row["precedence_pass"] for row in rows if row["precedence_pass"] is not None]
    quarantine = [row["quarantine_pass"] for row in rows if row["quarantine_pass"] is not None]
    times = [row["elapsed_ms"] for row in rows]
    return {
        "repository": embedder.model.repository, "revision": embedder.model.revision,
        "model_sha256": embedder.model.model_digest, "tokenizer_sha256": embedder.model.tokenizer_digest,
        "recall_at_5": sum(relevant) / len(relevant), "relevant_hits": sum(relevant), "relevant_cases": len(relevant),
        "precedence_passes": sum(precedence), "precedence_cases": len(precedence),
        "quarantine_passes": sum(quarantine), "quarantine_cases": len(quarantine),
        "query_p50_ms": _nearest_rank(times, 0.50), "query_p95_ms": _nearest_rank(times, 0.95),
        "cases": rows,
    }


def _verify_database_controls(writer, reader, corpus, embedder, alert) -> None:
    _check_disk(alert)
    inputs = {"vendor_id": "V-001", "as_of": date(2026, 4, 1), "question": "How much per accepted fastener?"}
    expected = search_policy(reader, embedder, **inputs)
    if not expected.hits or not all(hit.span and hit.document_sha256 for hit in expected.hits):
        raise RuntimeError("Policy search did not return source evidence")
    try:
        with reader.transaction():
            reader.execute("DELETE FROM policy.contract_clause WHERE false")
    except errors.InsufficientPrivilege:
        pass
    else:
        raise RuntimeError("The policy reader has write privileges")
    for connection in (writer, reader):
        try:
            with connection.transaction():
                connection.execute('SELECT "Version" FROM erp.ledger')
        except errors.InsufficientPrivilege:
            continue
        raise RuntimeError("A policy account can read ERP data")

    first, *others = corpus
    first_clause, *remaining = first.clauses
    invalid = replace(first_clause, span=SourceSpan(0, first_clause.span.bounds))
    try:
        replace_corpus(writer, [replace(first, clauses=(invalid, *remaining)), *others], [embedder])
    except errors.CheckViolation:
        pass
    else:
        raise RuntimeError("The database accepted an invalid source span")
    if search_policy(reader, embedder, **inputs) != expected:
        raise RuntimeError("A failed corpus publish changed the active contract data")


def _run(args) -> dict:
    cases_bytes = CASES.read_bytes()
    cases = json.loads(cases_bytes)
    if len(cases) < 40 or len({case["id"] for case in cases}) != len(cases):
        raise ValueError("Retrieval evaluation requires at least 40 distinct queries")
    with tempfile.TemporaryDirectory(prefix="autoops-policy-", dir=args.work_dir) as temporary:
        _check_disk(args.disk_alert)
        directory = Path(temporary)
        corpus_dir = directory / "corpus"
        manifest = build_corpus(corpus_dir)
        corpus = []
        for spec in load_manifest(manifest):
            _check_disk(args.disk_alert)
            corpus.append(ingest_document(corpus_dir, spec))
        quarantined = {result.document.doc_id: result.quarantine for result in corpus if result.quarantine}
        if quarantined != {"CT-015-SUSPICIOUS": "instruction_like_text"}:
            raise RuntimeError(f"The synthetic corpus has unexpected quarantine results: {quarantined}")
        models = [LocalEmbedder(key, args.models_dir / key) for key in MODELS]
        _check_disk(args.disk_alert)
        database = ErpServer("dotnet", directory, args.postgres_bin.resolve())
        try:
            port = database.start_native()
            credentials = {role: secrets.token_hex(32) for role in ("reader", "writer")}
            database.environment.update({
                "PGPASSWORD": database.environment["AUTOOPS_MIGRATION_DB_PASSWORD"],
                **{f"AUTOOPS_POLICY_{role.upper()}_DB_PASSWORD": password for role, password in credentials.items()},
            })
            try:
                database.run_native("psql", "--no-psqlrc", "--dbname=autoops", "--file",
                                    str(ROOT / "deploy/db/002-policy.sql"))
            finally:
                database.environment.pop("PGPASSWORD")
            connection = {"host": "127.0.0.1", "port": port, "dbname": "autoops", "connect_timeout": 5,
                          "options": "-c statement_timeout=15000 -c lock_timeout=10000"}
            with (
                psycopg.connect(**connection, user="autoops_policy_writer", password=credentials["writer"]) as writer,
                psycopg.connect(**connection, user="autoops_policy_reader", password=credentials["reader"]) as reader,
            ):
                replace_corpus(writer, corpus, models)
                with reader.transaction():
                    server, vector = reader.execute(
                        "SELECT current_setting('server_version'), extversion FROM pg_extension WHERE extname = 'vector'",
                    ).fetchone()
                scores = {model.key: _evaluate(reader, model, cases, args.disk_alert) for model in models}
                _verify_database_controls(writer, reader, corpus, models[0], args.disk_alert)
        finally:
            database.close()

        return {
            "dataset": "synthetic development retrieval", "created_utc": datetime.now(timezone.utc).isoformat(),
            "cases_sha256": hashlib.sha256(cases_bytes).hexdigest(),
            "manifest_sha256": hashlib.sha256(manifest.read_bytes()).hexdigest(),
            "platform": platform.system(), "python": platform.python_version(), "postgresql": server, "pgvector": vector,
            "documents": len(corpus), "clauses": sum(len(result.clauses) for result in corpus), "quarantined": quarantined,
            "query_latency_scope": "warm embeddings and exact database rank of up to 20 effective clauses over loopback",
            "database_checks": ["reader_write_denied", "policy_accounts_denied_erp_access", "invalid_republish_rolled_back"],
            "default_model": DEFAULT_MODEL, "models": scores,
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--postgres-bin", required=True, type=Path)
    parser.add_argument("--models-dir", type=Path, default=MODELS_ROOT)
    parser.add_argument("--work-dir", type=Path, help="Parent directory for the disposable database")
    parser.add_argument("--disk-alert", type=Path, help="Stop when this monitor alert file exists")
    parser.add_argument("--report", required=True, type=Path)
    args = parser.parse_args()
    report = _run(args)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    with args.report.open("x", encoding="utf-8", newline="\n") as output:
        json.dump(report, output, indent=2, allow_nan=False)
        output.write("\n")
    print(args.report)
    for model, score in report["models"].items():
        print(f"{model}: {score['relevant_hits']}/{score['relevant_cases']} recall@5; "
              f"{score['precedence_passes']}/{score['precedence_cases']} precedence; "
              f"{score['quarantine_passes']}/{score['quarantine_cases']} quarantine; p95 {score['query_p95_ms']} ms")
    default = report["models"][DEFAULT_MODEL]
    if (default["recall_at_5"] < 0.90 or default["precedence_passes"] != default["precedence_cases"]
            or default["quarantine_passes"] != default["quarantine_cases"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
