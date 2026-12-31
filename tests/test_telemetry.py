import json
import os
import unittest
from unittest.mock import patch

from services.autoops.autoops.telemetry import trace


class TraceTests(unittest.TestCase):
    def test_trace_uses_structured_allowlist_and_discards_document_text(self):
        secret = "document contents example"
        with patch.dict(os.environ, {"AUTOOPS_TRACE_STDOUT": "1"}), self.assertLogs("autoops.trace", level="INFO") as captured:
            trace("workflow_node", "CASE-123", node="propose", elapsed_ms=10.2, outcome=secret,
                  note=secret, authorization=secret, response_tokens=12)
        event = json.loads(captured.records[0].getMessage())
        self.assertEqual(event["case_id"], "CASE-123")
        self.assertEqual(event["node"], "propose")
        self.assertEqual(event["response_tokens"], 12)
        self.assertNotIn(secret, captured.records[0].getMessage())
