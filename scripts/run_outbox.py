"""Run the dedicated AutoOps outbox executor using credentials from the environment."""

from __future__ import annotations

import argparse
import logging
import os
import time

import psycopg

from services.autoops.autoops.erp_executor import ErpExecutor
from services.autoops.autoops.outbox_executor import deliver_once
from services.autoops.autoops.telemetry import setup_tracing


LOGGER = logging.getLogger(__name__)


def _connect():
    return psycopg.connect(os.environ["AUTOOPS_OUTBOX_DB_DSN"], connect_timeout=5, autocommit=True,
                           options="-c statement_timeout=10000 -c lock_timeout=5000")


def main() -> int:
    setup_tracing()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Try at most one queued action")
    args = parser.parse_args()
    variables = ("AUTOOPS_OUTBOX_DB_DSN", "AUTOOPS_ERP_URL", "AUTOOPS_ERP_EXECUTE_TOKEN")
    missing = [name for name in variables if not os.environ.get(name)]
    if missing:
        parser.error("Set " + ", ".join(missing))
    executor = ErpExecutor(os.environ["AUTOOPS_ERP_URL"], os.environ["AUTOOPS_ERP_EXECUTE_TOKEN"])
    try:
        while True:
            try:
                with _connect() as connection:
                    if args.once:
                        deliver_once(connection, executor)
                        return 0
                    while True:
                        if not deliver_once(connection, executor):
                            time.sleep(1)
            except (psycopg.InterfaceError, psycopg.OperationalError):
                LOGGER.warning("Outbox database connection unavailable")
                if args.once:
                    return 1
                time.sleep(5)
            except psycopg.Error:
                LOGGER.error("Outbox database rejected an operation")
                return 1
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
