"""Load the reviewed synthetic contract manifest into the policy schema."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import psycopg

from services.autoops.autoops.contract_ingest import ingest_document, load_manifest
from services.autoops.autoops.embeddings import DEFAULT_MODEL, LocalEmbedder
from services.autoops.autoops.policy_store import replace_corpus


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contracts-dir", type=Path, required=True)
    parser.add_argument("--models-dir", type=Path, default=Path(".local/embedding-models"))
    args = parser.parse_args()
    dsn = os.environ.get("AUTOOPS_POLICY_WRITER_DSN")
    if not dsn:
        parser.error("Set AUTOOPS_POLICY_WRITER_DSN for the restricted policy writer")
    docs = load_manifest(args.contracts_dir/"manifest.json")
    results = [ingest_document(args.contracts_dir, doc) for doc in docs]
    embedder = LocalEmbedder(DEFAULT_MODEL, args.models_dir/DEFAULT_MODEL)
    with psycopg.connect(dsn, connect_timeout=5, options="-c statement_timeout=15000 -c lock_timeout=5000") as database:
        replace_corpus(database, results, [embedder])
    print(json.dumps({"documents": len(results), "clauses": sum(len(doc.clauses) for doc in results),
                      "quarantined": {doc.document.doc_id: doc.quarantine for doc in results if doc.quarantine}}))


if __name__ == "__main__":
    main()
