"""Run the case-scoped read-only MCP server on loopback."""

import os
import logging
from pathlib import Path

import psycopg
import uvicorn

from services.autoops.autoops.case_mcp import CaseGrants, create_mcp_app
from services.autoops.autoops.embeddings import DEFAULT_MODEL, LocalEmbedder
from services.autoops.autoops.erp_client import ErpReadClient
from services.autoops.autoops.policy_store import search_policy


def main() -> None:
    logging.getLogger("mcp").setLevel(logging.CRITICAL)
    root = Path(__file__).resolve().parents[1]
    erp = ErpReadClient(os.environ["AUTOOPS_ERP_URL"], os.environ["AUTOOPS_ERP_READ_TOKEN"])
    grants = CaseGrants(bytes.fromhex(os.environ["AUTOOPS_MCP_SIGNING_KEY"]),
                       os.getenv("AUTOOPS_MCP_ORIGIN", "http://127.0.0.1:8310"))
    dsn = os.getenv("AUTOOPS_POLICY_READER_DSN")
    retrieve = None
    if dsn:
        models_root = Path(os.getenv("AUTOOPS_EMBEDDING_MODELS", root / ".local" / "embedding-models"))
        embedder = LocalEmbedder(DEFAULT_MODEL, models_root / DEFAULT_MODEL)

        def retrieve(vendor, on, question):
            with psycopg.connect(dsn, connect_timeout=5) as database:
                return search_policy(database, embedder, vendor_id=vendor, as_of=on, question=question)

    uvicorn.run(create_mcp_app(grants, erp, retrieve), host="127.0.0.1", port=grants.port,
                proxy_headers=False, access_log=False, server_header=False)


if __name__ == "__main__":
    main()
