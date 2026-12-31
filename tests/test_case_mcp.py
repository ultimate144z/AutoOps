import json
import secrets
import unittest
from datetime import date
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from scripts.benchmark_ollama import CATALOG
from services.autoops.autoops.case_mcp import VERSION, CaseGrants, create_mcp_app
from services.autoops.autoops.erp_client import ErpMatchSnapshot
from tests.test_matcher import build_case


class CaseMcpTests(unittest.TestCase):
    def setUp(self):
        defaults = json.loads(CATALOG.read_text(encoding="utf-8"))["defaults"]
        invoice, context = build_case(defaults, {})
        self.invoice = invoice
        self.context = context
        self.erp = Mock()
        self.erp.snapshot.return_value = ErpMatchSnapshot(3, 1, "PENDING", invoice, context)
        self.grants = CaseGrants(secrets.token_bytes(32), "http://127.0.0.1:8310")
        self.token = self.grants.issue("CASE-TEST", invoice.vendor_id, invoice.invoice_id, context.as_of)
        self.client = self.enterContext(TestClient(create_mcp_app(self.grants, self.erp), base_url=self.grants.origin))

    def rpc(self, *, token, name=None, arguments=None):
        method = "tools/call" if name else "tools/list"
        headers = {"Mcp-Protocol-Version": VERSION, "Mcp-Method": method, "Accept": "application/json, text/event-stream"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        params = {"_meta": {"io.modelcontextprotocol/protocolVersion": VERSION,
                            "io.modelcontextprotocol/clientCapabilities": {},
                            "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "1"}}}
        if name:
            headers["Mcp-Name"] = name
            params.update(name=name, arguments=arguments or {})
        return self.client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})

    def test_catalog_has_only_read_tools_and_actions_cannot_be_reached(self):
        result = self.rpc(token=self.token).json()["result"]["tools"]
        self.assertEqual({item["name"] for item in result}, {"get_invoice", "get_purchase_order", "get_goods_receipts",
                                                               "list_vendor_invoices", "search_contract_clauses"})
        self.assertTrue(all(item["annotations"]["readOnlyHint"] for item in result))
        denied = self.rpc(token=self.token, name="release_invoice", arguments={"invoice_id": self.invoice.invoice_id}).json()
        self.assertTrue(denied.get("error") or denied["result"]["isError"])
        self.erp.snapshot.assert_not_called()

    def test_cross_case_invoice_and_vendor_denied_before_fetch(self):
        for name, args in (("get_invoice", {"invoice_id": "OTHER-INVOICE"}),
                           ("list_vendor_invoices", {"vendor_id": "OTHER-VENDOR"})):
            with self.subTest(tool=name):
                denied = self.rpc(token=self.token, name=name, arguments=args).json()["result"]
                self.assertTrue(denied["isError"])
                self.assertIsNone(denied.get("structuredContent"))
        self.erp.snapshot.assert_not_called()
        allowed = self.rpc(token=self.token, name="get_invoice", arguments={"invoice_id": self.invoice.invoice_id})
        self.assertEqual(allowed.json()["result"]["structuredContent"]["invoice_id"], self.invoice.invoice_id)
        self.erp.snapshot.assert_called_once_with(self.invoice.invoice_id, self.context.as_of)

    def test_unsigned_or_wrong_scope_credentials_are_denied(self):
        other = CaseGrants(self.grants.key, "http://127.0.0.1:8311")
        wrong = other.issue("CASE-TEST", self.invoice.vendor_id, self.invoice.invoice_id, date(2026, 2, 2))
        for token in (None, wrong, "untrusted"):
            self.assertEqual(self.rpc(token=token).status_code, 401)

    def test_expired_grant_cannot_reach_the_sdk_tool(self):
        with patch("services.autoops.autoops.case_mcp.time.time", return_value=1_700_000_000):
            expired = self.grants.issue("CASE-TEST", self.invoice.vendor_id, self.invoice.invoice_id, self.context.as_of)
        self.assertEqual(self.rpc(token=expired, name="get_invoice", arguments={"invoice_id": self.invoice.invoice_id}).status_code, 401)
        self.erp.snapshot.assert_not_called()
