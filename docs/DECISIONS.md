# AutoOps decision log

Use this log for accepted decisions and link to a longer ADR when a choice needs more explanation. Record the date, alternatives considered, reason, trade-offs, and verification. Dependency entries also need the exact version, purpose, license, maintenance status, and advisory check. Record pinning and integrity details in the appropriate lockfile or build configuration.

## 2026-12-30 · Owner decisions

- Keep Apache License 2.0 for the project.
- The agent may author the M0 synthetic cases and review generated cases. Record authorship and reviewer identity, preserve the minimum of 20 curated cases, and keep any owner-authored set separate. Record the absence of independent review in results where applicable. This updates the owner-specific authorship and review steps in sections 11 and 17 of the spec.
- Keep spending at $0. The owner approved the local release and comparing real Ollama models under the same synthetic development benchmark. S6 uses a runnable local demo and recorded walkthrough for this release. Hosted provider and public deployment evidence remain separate.
- The owner runs publication. Preserve stageable file groups and test results for each handoff.

## Implemented decisions

| Decision | Reason and verification |
| --- | --- |
| CPython 3.14.11 and .NET 10 SDK 10.0.405 | These are maintained releases. The workspace-only Windows distributions matched upstream checksums. The Python suite runs with the targeted CPython version. The ERP compiles with .NET 10. [Python release](https://www.python.org/downloads/release/python-31411/) · [.NET release](https://dotnet.microsoft.com/en-us/download/dotnet/10.0) |
| Full SHA pins for CI | Checkout v7.0.1, Setup Python v7.1.0, and Setup .NET v6.1.0 are maintained MIT-licensed Actions. The official release refs were resolved before use. Reviewed publisher advisory pages and the newer checkout defaults. Workflows grant contents read access, disable persisted Git credentials, and use public PR or push events. [Checkout release](https://github.com/actions/checkout/releases/tag/v7.0.1) · [Setup Python release](https://github.com/actions/setup-python/releases/tag/v7.1.0) · [Setup .NET release](https://github.com/actions/setup-dotnet/releases/tag/v6.1.0) · [GitHub security guidance](https://docs.github.com/en/actions/reference/security/secure-use) |
| ASP.NET Core OpenAPI 10.0.16, EF Core 10.0.16, and Npgsql EF Core 10.0.4 | The first two are Microsoft MIT packages for contract generation and persistence. Npgsql's PostgreSQL-licensed provider connects EF Core to Postgres. NuGet restore uses only nuget.org and audits transitive packages. The lockfile records exact versions and content hashes. The API schema is tested over HTTP. [OpenAPI package](https://www.nuget.org/packages/Microsoft.AspNetCore.OpenApi/10.0.16) · [EF Core release](https://www.nuget.org/packages/Microsoft.EntityFrameworkCore/10.0.16) · [Npgsql package](https://www.nuget.org/packages/Npgsql.EntityFrameworkCore.PostgreSQL/10.0.4) · [Npgsql advisories](https://github.com/npgsql/npgsql/security/advisories) |
| One ERP-wide version for the simulator | A single locked row serializes the simulator's write transactions. An intervening write invalidates prior snapshots, including unrelated invoices. This conservatively handles invoices that share a receipt without duplicating locks and reservation rules in multiple services. Later load measurements can justify narrower version scopes. |
| Thin read-only ERP client | The Python client consumes the documented matching snapshot and checks invoice, vendor, and PO scope before constructing matcher inputs. It parses money from JSON directly to decimals and keeps service credentials separated. The small HTTP interface does not warrant a generated client at this stage. |
| Store labels separately from seed inputs | The seed generator emits ERP documents and evaluation ground truth to separate files. The curated cases include agent authorship. Generated and curated labels are reserved for the evaluation process. |
| Isolated LangGraph and MCP dependency lock | The spikes use MIT-licensed LangGraph and its Postgres checkpointer for persistence, LGPL-3.0-only Psycopg for database access, MIT-licensed MCP for the HTTP route and token boundary, MIT-licensed Pydantic for typed schemas, and BSD-3-Clause HTTPX for in-process requests. The lock pins exact releases and hashes separately from the runtime code. Reviewed package metadata, maintainer releases, and 62 exact version entries through OSV. The Windows runtime uses a verified uv 0.13.15 binary for package resolution. [LangGraph](https://pypi.org/project/langgraph/1.3.3/) · [Checkpointer](https://pypi.org/project/langgraph-checkpoint-postgres/3.3.0/) · [Psycopg](https://pypi.org/project/psycopg/3.3.10/) · [MCP](https://pypi.org/project/mcp/2.3.0/) · [Pydantic](https://pypi.org/project/pydantic/2.14.4/) · [HTTPX](https://pypi.org/project/httpx/0.29.0/) · [OSV queries](https://google.github.io/osv.dev/api/) |

## Pending design decisions

| Decision | Target | Evidence needed |
| --- | --- | --- |
| Linux CI verification | M0–M1 | A clean Linux checkout runs the pinned workflow after the owner publishes the phase branch. |
| Workflow and MCP integration | M3 | The isolated M0 spikes verify library behavior. The actual workflow must bind signed approvals and case grants to the case service and preserve outbox safety on restart. |
| ERP concurrency and idempotency acceptance | M1 | A real Postgres run verifies drift, concurrent replay, result persistence, and conflict on key reuse with a different request. |
| Amount and evidence policy | M1–M3 | Written rounding and exception precedence rules, tests for exact arithmetic, and explicit review behavior when contract evidence is ambiguous. |
| Embedding model and index | M2 | Measured retrieval quality and resource use, license review, and reproducible model revision. |
| Approval, outbox, and workflow state | M3 | Atomic approval-to-outbox persistence, successful recovery after checkpoint replay, and a successful ERP replay after an interrupted delivery. |
| Evaluation and tracing choices | M4–M5 | Measured development-set variance and provider cost, plus tracing retention, access controls, and redaction verification. |

Owner decisions and their timing are listed in the [build plan](BUILD_PLAN.md).
