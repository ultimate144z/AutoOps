"""Emit allow-listed, case-correlated JSON without recording document contents."""

from __future__ import annotations

import json
import logging
import math
import os
import re
from datetime import datetime, timezone


LOGGER = logging.getLogger("autoops.trace")
SAFE_CODE = re.compile(r"[A-Za-z0-9._:/-]{1,128}")
TEXT_FIELDS = frozenset({"node", "outcome", "model", "prompt_sha256", "evidence_sha256", "input_sha256",
                         "action", "erp_action_id", "failure"})
NUMBER_FIELDS = frozenset({"elapsed_ms", "clause_count", "quarantine_count", "prompt_tokens", "response_tokens", "attempt"})


def setup_tracing() -> None:
    if os.getenv("AUTOOPS_TRACE_STDOUT") != "1" or LOGGER.handlers:
        return
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(message)s"))
    LOGGER.addHandler(handler)
    LOGGER.setLevel(logging.INFO)
    LOGGER.propagate = False


def trace(event: str, case_id: str | None, **fields) -> None:
    if (os.getenv("AUTOOPS_TRACE_STDOUT") != "1" or not LOGGER.isEnabledFor(logging.INFO)
            or not isinstance(case_id, str) or SAFE_CODE.fullmatch(case_id) is None):
        return
    if SAFE_CODE.fullmatch(event) is None:
        return
    values = {key: value for key, value in fields.items()
              if ((key in TEXT_FIELDS and isinstance(value, str) and SAFE_CODE.fullmatch(value) is not None)
                  or (key in NUMBER_FIELDS and type(value) in (int, float) and 0 <= value <= 10**12 and math.isfinite(value)))}
    LOGGER.info(json.dumps({"time": datetime.now(timezone.utc).isoformat(), "event": event, "case_id": case_id, **values},
                           separators=(",", ":"), allow_nan=False))
