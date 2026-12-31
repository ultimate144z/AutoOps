"""Exercise a read-only MCP tool through its authenticated Streamable HTTP route."""

import asyncio
import secrets
import time
from typing import Annotated

import httpx
from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import AnyHttpUrl, BaseModel, Field


ORIGIN = "http://127.0.0.1:8310"
RESOURCE = f"{ORIGIN}/mcp"
PROTOCOL_VERSION = "2026-07-28"
DESCRIPTION = "Read a synthetic invoice only when it belongs to the authorized case and vendor."
DOCUMENTS = {
    "INV-1": ("CASE-1", "V-1"),
    "INV-2": ("CASE-2", "V-1"),
    "INV-3": ("CASE-3", "V-2"),
}


class InvoiceSummary(BaseModel):
    invoice_id: str
    vendor_id: str


class FixtureVerifier(TokenVerifier):
    def __init__(self, issued: dict[str, AccessToken]):
        self.issued = issued

    async def verify_token(self, token: str) -> AccessToken | None:
        return self.issued.get(token)


def issue(resource: str, *, expired: bool = False) -> AccessToken:
    return AccessToken(
        token=secrets.token_urlsafe(32), client_id="spike-client", scopes=["erp.read"],
        resource=resource, expires_at=int(time.time()) + (-60 if expired else 60),
        claims={"case_id": "CASE-1", "vendor_id": "V-1"},
    )


def application(tokens: list[AccessToken]):
    server = MCPServer(
        "autoops scope spike",
        token_verifier=FixtureVerifier({token.token: token for token in tokens}),
        auth=AuthSettings(
            issuer_url=AnyHttpUrl("https://issuer.invalid"),
            resource_server_url=AnyHttpUrl(RESOURCE),
            required_scopes=["erp.read"],
            validate_token_resource=True,
        ),
        subscriptions=False,
    )

    @server.tool(
        description=DESCRIPTION,
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    def get_invoice(invoice_id: Annotated[str, Field(pattern=r"^INV-[0-9]+$", max_length=16)]) -> InvoiceSummary:
        token = get_access_token()
        claims = token.claims if token else None
        scope = (claims.get("case_id"), claims.get("vendor_id")) if claims else None
        document = DOCUMENTS.get(invoice_id)
        if document is None or scope != document:
            raise ToolError("Invoice unavailable in this case.")
        return InvoiceSummary(invoice_id=invoice_id, vendor_id=document[1])

    return server.streamable_http_app(json_response=True, stateless_http=True, max_request_body_size=8192)


async def rpc(
    client: httpx.AsyncClient, method: str, *, token: AccessToken | None = None, invoice_id: str | None = None
) -> httpx.Response:
    headers = {
        "Accept": "application/json, text/event-stream",
        "Mcp-Protocol-Version": PROTOCOL_VERSION,
        "Mcp-Method": method,
    }
    if token:
        headers["Authorization"] = f"Bearer {token.token}"
    parameters: dict[str, object] = {
        "_meta": {
            "io.modelcontextprotocol/protocolVersion": PROTOCOL_VERSION,
            "io.modelcontextprotocol/clientCapabilities": {},
            "io.modelcontextprotocol/clientInfo": {"name": "autoops-scope-spike", "version": "1"},
        },
    }
    if invoice_id:
        headers["Mcp-Name"] = "get_invoice"
        parameters.update({"name": "get_invoice", "arguments": {"invoice_id": invoice_id}})
    payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": parameters}
    return await client.post("/mcp", headers=headers, json=payload)


def require(check: bool, message: str) -> None:
    if not check:
        raise RuntimeError(message)


async def main() -> None:
    valid, wrong_resource, expired = issue(RESOURCE), issue(ORIGIN + "/other"), issue(RESOURCE, expired=True)
    app = application([valid, wrong_resource, expired])
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(base_url=ORIGIN, transport=httpx.ASGITransport(app=app)) as client:
            catalog = await rpc(client, "tools/list", token=valid)
            require(catalog.status_code == 200, f"Valid catalog request failed with HTTP {catalog.status_code}")
            tools = catalog.json()["result"]["tools"]
            require([tool["name"] for tool in tools] == ["get_invoice"], "Read-only tool catalog drift")
            tool = tools[0]
            require(tool["description"] == DESCRIPTION and tool["annotations"]["readOnlyHint"], "Tool metadata drift")
            require(tool["inputSchema"]["required"] == ["invoice_id"], "Required tool arguments drift")
            require(
                tool["inputSchema"]["properties"]["invoice_id"] == {
                    "maxLength": 16, "pattern": "^INV-[0-9]+$", "title": "Invoice Id", "type": "string",
                },
                "Tool argument schema drift",
            )
            accepted = await rpc(client, "tools/call", token=valid, invoice_id="INV-1")
            require(
                accepted.json()["result"]["structuredContent"] == {"invoice_id": "INV-1", "vendor_id": "V-1"},
                "Authorized case read failed",
            )
            for invoice_id in ("INV-2", "INV-3", "INV-999"):
                denied = await rpc(client, "tools/call", token=valid, invoice_id=invoice_id)
                result = denied.json()["result"]
                require(result.get("isError") is True and not result.get("structuredContent"), "Case scope leaked")
            for token in (None, wrong_resource, expired):
                denied = await rpc(client, "tools/list", token=token)
                require(denied.status_code == 401, "Invalid credential reached the tool catalog")
    print("Verified MCP schema, valid scoped read, cross-case and cross-vendor denials, and invalid credentials.")


if __name__ == "__main__":
    asyncio.run(main())
