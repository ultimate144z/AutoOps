# R2 · MCP transport and scope

Reviewed 2026-12-30.

The published transport revision is 2026-07-28. Its Streamable HTTP binding uses a single endpoint and JSON or request-scoped event streams. The official Python SDK supports this binding. The app will expose a fixed set of internal read-only tools and validate a caller credential issued for the MCP service. The token provides a case and vendor constraint. Resolve and enforce the corresponding PO, invoice, and policy scope on the server before returning data. [MCP specification](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports) · [MCP security guidance](https://modelcontextprotocol.io/docs/2026-07-28/tutorials/security/security_best_practices) · [Python SDK](https://pypi.org/project/mcp/)

The spike ran against the actual Streamable HTTP ASGI route on SDK 2.3.0 using the 2026-07-28 per-request protocol metadata. A scoped request read its synthetic invoice. A second case for the same vendor, a different vendor, and an unknown invoice all received the same tool error without a structured result. Requests with missing, expired, or wrong-audience credentials received HTTP 401. The tool list, description, and argument schema match the baseline.

The spike uses ephemeral opaque fixture tokens. The production MCP phase must implement issuance for authenticated cases and protect the transport inside the deployment. [Runnable spike](../../spikes/mcp_scope.py) · [SDK HTTP authorization](https://py.sdk.modelcontextprotocol.io/run/authorization/)
