"""Run the local AutoOps case API and review console."""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path


def create_from_environment():
    # The local workflow never exports case contents through LangSmith's autotracing hooks.
    os.environ["LANGSMITH_TRACING"] = "false"
    os.environ["LANGCHAIN_TRACING_V2"] = "false"
    import psycopg

    from services.autoops.autoops.approval_tokens import ApprovalSigner
    from services.autoops.autoops.case_api import create_app
    from services.autoops.autoops.case_auth import SessionAuth
    from services.autoops.autoops.case_graph import WorkflowInputs
    from services.autoops.autoops.case_mcp import CaseGrants
    from services.autoops.autoops.cases import CaseService, utc_business_date
    from services.autoops.autoops.embeddings import DEFAULT_MODEL, LocalEmbedder
    from services.autoops.autoops.erp_client import ErpReadClient
    from services.autoops.autoops.policy_store import search_policy
    from services.autoops.autoops.review_policy import load_review_policy
    from services.autoops.autoops.telemetry import setup_tracing
    from services.autoops.autoops.term_reader import LocalTermReader

    root = Path(__file__).resolve().parents[1]
    setup_tracing()
    erp = ErpReadClient(os.environ["AUTOOPS_ERP_URL"], os.environ["AUTOOPS_ERP_READ_TOKEN"])
    policy = load_review_policy(root / "policy")
    policy_dsn = os.getenv("AUTOOPS_POLICY_READER_DSN")
    reader = None
    if os.getenv("AUTOOPS_OLLAMA_PORT"):
        reader = LocalTermReader(int(os.environ["AUTOOPS_OLLAMA_PORT"]), *filter(None, [os.getenv("AUTOOPS_OLLAMA_MODEL")]))
    retrieve = None
    if policy_dsn:
        model_root = Path(os.getenv("AUTOOPS_EMBEDDING_MODELS", root / ".local" / "embedding-models"))
        embedder = LocalEmbedder(DEFAULT_MODEL, model_root / DEFAULT_MODEL)

        def retrieve(vendor, on, question):
            with psycopg.connect(policy_dsn, connect_timeout=5) as database:
                return search_policy(database, embedder, vendor_id=vendor, as_of=on, question=question)

    def connect():
        return psycopg.connect(os.environ["AUTOOPS_WORKFLOW_DB_DSN"], autocommit=True, connect_timeout=5,
                               options="-c statement_timeout=10000 -c lock_timeout=5000")

    approval_key = bytes.fromhex(os.environ["AUTOOPS_APPROVAL_SIGNING_KEY"])
    session_key = bytes.fromhex(os.environ["AUTOOPS_SESSION_SIGNING_KEY"])
    mcp_origin = os.getenv("AUTOOPS_MCP_ORIGIN")
    grant_key = bytes.fromhex(os.environ["AUTOOPS_MCP_SIGNING_KEY"]) if mcp_origin else None
    if approval_key == session_key or grant_key in {approval_key, session_key}:
        raise ValueError("The session, approval, and investigation keys must be independently generated")
    investigate = CaseGrants(grant_key, mcp_origin).history if mcp_origin else None
    inputs = WorkflowInputs(erp.snapshot, policy, retrieve, investigate=investigate, read_terms=reader)
    demo_date = date.fromisoformat(os.environ["AUTOOPS_BUSINESS_DATE"]) if os.getenv("AUTOOPS_BUSINESS_DATE") else None
    service = CaseService(connect, os.environ["AUTOOPS_CHECKPOINT_DSN"], inputs, ApprovalSigner(approval_key),
                          (lambda: demo_date) if demo_date is not None else utc_business_date)
    return create_app(service, SessionAuth(session_key, os.environ["AUTOOPS_ACCOUNTS_JSON"]),
                      os.environ.get("AUTOOPS_ORIGIN", "http://127.0.0.1:8080"))


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(create_from_environment(), host="127.0.0.1", port=int(os.getenv("AUTOOPS_PORT", "8080")),
                proxy_headers=False, access_log=False, server_header=False)
