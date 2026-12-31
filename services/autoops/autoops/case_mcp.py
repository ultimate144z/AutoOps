"""An authenticated MCP surface restricted to one stored case and vendor."""

from __future__ import annotations

import http.client
import json
import time
from contextlib import closing
from datetime import date
from typing import Annotated
from urllib.parse import urlsplit

import jwt
from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import AnyHttpUrl, BaseModel, Field

from .domain import validate_identifier
from .erp_client import ErpProtocolError, ErpReadClient


VERSION = "2026-07-28"
ISSUER = "autoops-case-service"
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
IDENTIFIER = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")]
RESOURCE_SCOPE = "erp.read"


class InvoiceSummary(BaseModel):
    invoice_id: str
    vendor_id: str
    currency: str
    total: str
    status: str


class VendorHistory(BaseModel):
    vendor_id: str
    invoices: list[dict[str, str]]


class CaseGrants(TokenVerifier):
    def __init__(self, signing_key: bytes, origin: str):
        url = urlsplit(origin)
        if (url.scheme != "http" or url.hostname != "127.0.0.1" or url.port is None or url.username or url.password
                or url.path or url.query or url.fragment or len(signing_key) < 32):
            raise ValueError("Set a loopback MCP origin and an independent 32-byte signing key")
        self.key = signing_key
        self.origin = origin
        self.resource = origin + "/mcp"
        self.port = url.port

    def issue(self, case_id: str, vendor_id: str, invoice_id: str, as_of: date) -> str:
        for value in (case_id, vendor_id, invoice_id):
            validate_identifier(value, "Grant identity")
        now = int(time.time())
        return jwt.encode({"iss": ISSUER, "aud": self.resource, "iat": now, "exp": now+60,
                           "sub": case_id, "scope": RESOURCE_SCOPE, "vendor": vendor_id,
                           "invoice": invoice_id, "as_of": as_of.isoformat()}, self.key, algorithm="HS256")

    async def verify_token(self, token: str) -> AccessToken | None:
        if not 1 <= len(token) <= 2048:
            return None
        try:
            claims = jwt.decode(token, self.key, algorithms=["HS256"], issuer=ISSUER, audience=self.resource,
                                options={"require": ["iss", "aud", "iat", "exp", "sub", "scope", "vendor", "invoice", "as_of"]})
            for name in ("sub", "vendor", "invoice"):
                validate_identifier(claims[name], "Grant identity")
            date.fromisoformat(claims["as_of"])
            if claims["scope"] != RESOURCE_SCOPE or claims["exp"] - claims["iat"] != 60:
                return None
        except (ValueError, TypeError, jwt.InvalidTokenError):
            return None
        return AccessToken(token=token, client_id=ISSUER, scopes=[RESOURCE_SCOPE], resource=self.resource,
                           expires_at=claims["exp"], claims=claims)

    def history(self, case_id: str, vendor_id: str, invoice_id: str, as_of: date) -> dict:
        token = self.issue(case_id, vendor_id, invoice_id, as_of)
        payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "list_vendor_invoices", "arguments": {"vendor_id": vendor_id, "limit": 5},
            "_meta": {"io.modelcontextprotocol/protocolVersion": VERSION,
                      "io.modelcontextprotocol/clientCapabilities": {},
                      "io.modelcontextprotocol/clientInfo": {"name": ISSUER, "version": "1"}},
        }}
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream", "Mcp-Protocol-Version": VERSION,
                   "Mcp-Method": "tools/call", "Mcp-Name": "list_vendor_invoices"}
        with closing(http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)) as message:
            message.request("POST", "/mcp", json.dumps(payload), headers)
            response = message.getresponse()
            raw = response.read(16_385)
            if response.status != 200 or len(raw) > 16_384:
                raise OSError("Read-only investigation is unavailable")
        value = json.loads(raw)
        if not isinstance(value, dict) or not isinstance(value.get("result"), dict):
            raise ValueError("Read-only investigation did not return a result")
        result = value["result"]
        if result.get("isError") or not isinstance(result.get("structuredContent"), dict):
            raise ValueError("Read-only investigation did not return scoped data")
        return result["structuredContent"]


def create_mcp_app(grants: CaseGrants, erp: ErpReadClient, retrieve=None):
    server = MCPServer("AutoOps read-only case tools", token_verifier=grants, subscriptions=False,
                       auth=AuthSettings(issuer_url=AnyHttpUrl(grants.origin),
                                         resource_server_url=AnyHttpUrl(grants.resource), required_scopes=[RESOURCE_SCOPE],
                                         validate_token_resource=True))

    def scope(target: str | None = None, *, key: str = "invoice"):
        token = get_access_token()
        claims = token.claims if token else None
        if not claims or (target is not None and target != claims[key]):
            raise ToolError("Evidence is unavailable in this case.")
        try:
            snapshot = erp.snapshot(claims["invoice"], date.fromisoformat(claims["as_of"]))
        except ErpProtocolError:
            raise ToolError("Evidence is unavailable in this case.") from None
        if snapshot.invoice.vendor_id != claims["vendor"]:
            raise ToolError("Evidence is unavailable in this case.")
        return claims, snapshot

    def purchase_order(snapshot, po_id):
        value = next((row for row in snapshot.context.orders if row.order_id == po_id), None)
        if value is None or value.vendor_id != snapshot.invoice.vendor_id:
            raise ToolError("Purchase order is unavailable in this case.")
        return value

    @server.tool(description="Read the authorized case invoice summary.", annotations=READ_ONLY)
    def get_invoice(invoice_id: IDENTIFIER) -> InvoiceSummary:
        _, snapshot = scope(invoice_id)
        current = snapshot.invoice
        return InvoiceSummary(invoice_id=current.invoice_id, vendor_id=current.vendor_id, currency=current.currency,
                              total=str(current.total), status=snapshot.invoice_status)

    @server.tool(description="Read a purchase order already linked to the authorized case.", annotations=READ_ONLY)
    def get_purchase_order(po_id: IDENTIFIER) -> dict:
        _, snapshot = scope()
        value = purchase_order(snapshot, po_id)
        return {"po_id": po_id, "vendor_id": value.vendor_id, "currency": value.currency,
                "status": value.status.value, "lines": [{"id": line.line_id, "quantity": str(line.quantity),
                                                         "unit_price": str(line.unit_price)} for line in value.lines[:20]]}

    @server.tool(description="Read goods movements for a purchase order linked to the authorized case.", annotations=READ_ONLY)
    def get_goods_receipts(po_id: IDENTIFIER) -> dict:
        _, snapshot = scope()
        purchase_order(snapshot, po_id)
        return {"po_id": po_id, "receipts": [{"po_line": move.reference.line_id, "date": move.posted_on.isoformat(),
                                             "quantity": str(move.quantity), "kind": move.kind.value}
                                            for move in snapshot.context.movements
                                            if move.reference.purchase_order_id == po_id][:30]}

    @server.tool(description="Read recent invoice summaries in the authorized vendor case snapshot.", annotations=READ_ONLY)
    def list_vendor_invoices(vendor_id: IDENTIFIER, limit: Annotated[int, Field(ge=1, le=10)] = 5) -> VendorHistory:
        _, snapshot = scope(vendor_id, key="vendor")
        history = sorted((item.invoice for item in snapshot.context.history if item.invoice.vendor_id == vendor_id),
                         key=lambda invoice: (invoice.issued_on, invoice.invoice_id), reverse=True)
        return VendorHistory(vendor_id=vendor_id, invoices=[{"invoice_id": item.invoice_id, "total": str(item.total),
                                                            "currency": item.currency} for item in history[:limit]])

    @server.tool(description="Search effective contract terms for the authorized vendor and assessment date.", annotations=READ_ONLY)
    def search_contract_clauses(query: Annotated[str, Field(min_length=1, max_length=400)],
                                k: Annotated[int, Field(ge=1, le=5)] = 3) -> dict:
        claims, _ = scope()
        if retrieve is None:
            raise ToolError("Contract search is unavailable.")
        result = retrieve(claims["vendor"], date.fromisoformat(claims["as_of"]), query)
        return {"clauses": [{"id": hit.clause_id, "page": hit.span.page, "text": hit.text[:1500]} for hit in result.hits[:k]]}

    return server.streamable_http_app(json_response=True, stateless_http=True, max_request_body_size=8192)
