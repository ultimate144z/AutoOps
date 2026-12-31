"""Run both M0 validation spikes with native Postgres and ephemeral credentials."""

import argparse
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

from psycopg.conninfo import make_conninfo

from scripts.test_erp import ErpServer, ROOT


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--postgres-bin", type=Path, required=True)
    args = parser.parse_args()
    work = ROOT / ".local"
    work.mkdir(exist_ok=True)
    environment = {**os.environ, "LANGSMITH_TRACING": "false", "LANGCHAIN_TRACING_V2": "false"}
    with tempfile.TemporaryDirectory(dir=work) as directory:
        database = ErpServer("dotnet", Path(directory), args.postgres_bin)
        try:
            port = database.start_native()
            environment["AUTOOPS_SPIKE_DSN"] = make_conninfo(
                host="127.0.0.1", port=port, dbname="autoops", user="autoops_migrator",
                password=database.environment["AUTOOPS_MIGRATION_DB_PASSWORD"], sslmode="disable",
            )
            thread_id = secrets.token_hex(16)
            for step in ("pause", "resume"):
                subprocess.run(
                    [sys.executable, "-m", "spikes.langgraph_resume", step, thread_id],
                    cwd=ROOT, env=environment, timeout=45, check=True,
                )
        finally:
            database.close()
    environment.pop("AUTOOPS_SPIKE_DSN")
    subprocess.run([sys.executable, "-m", "spikes.mcp_scope"], cwd=ROOT, env=environment, timeout=20, check=True)


if __name__ == "__main__":
    main()
