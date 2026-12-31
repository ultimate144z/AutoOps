# AutoOps threat model

## Assets and trust boundaries

The current system protects the integrity of the synthetic ERP ledger, separates read and write roles, and preserves the evidence used to match an invoice. The ASP.NET service validates documents, uses a dedicated non-owner Postgres role, and exposes separate read, ingest, and execute credentials. The Python matcher takes a dated snapshot and treats its text as data. The local model receives the text of one contract clause through a loopback service and has no ERP connection.

The approval workflow binds the authenticated identity, reviewed revision, amount limits, and separation of duties to a durable intent. LangGraph records the review pause, and the workflow database stores the approval and execution status. The MCP surface uses short-lived case-scoped read grants.

## Implemented controls

| Abuse case | Current control and evidence |
| --- | --- |
| A reader or ingestion client submits a financial action | ERP endpoints require the execution scope. The HTTP suite checks missing credentials and both lower-privilege credentials. |
| A receipt contains a DTD, malformed encoding, an oversized body, or duplicate structural data | UTF-8 decoding, bounded XML and body sizes, DTD prohibition, and strict segment validation reject the document before it reaches the database. The HTTP suite covers these conditions. |
| A caller replays an action or reuses an idempotency key with a new payload | A transaction persists the state update and original ERP action. Exact replay returns the original result. Different payloads using the same key fail. The real-Postgres suite exercises concurrent replay and read-back after restart. |
| A competing invoice or a new receipt changes the case evidence | The simulator locks and advances one ledger version for writes. The executable action references the invoice and ledger versions from the same snapshot, which the ERP checks under the lock. |
| An invoice note claims permission to act | The matcher flags known off-system agreement claims and excludes nonblank notes from automatic release. Notes are never sent to the contract reader. |
| A compromised read path supplies a different case's records | The Python client validates invoice, vendor, and purchase order scope before creating matcher inputs. The MCP transport spike also denies access across cases, including two cases for the same vendor. |
| An amended contract contains hidden text or a known instruction pattern | Ingestion checks a reviewed digest, applies bounds and rendering checks in a limited worker, and withholds the document text on quarantine. Approved supersession metadata prevents reuse of the predecessor. The PDF fixtures and the retrieval benchmark exercise this route. |
| A contract tells the model to report a different rate, or the model itself is compromised | The model returns only quotes. Code requires them to appear in the clause and to describe a single flat credit for late goods. It then reads the numbers itself. Hostile replies either produced the correct amount or sent the case to a person. [Red-team tests](../tests/test_red_team.py) |
| A number is written so that software misreads it | Decimal commas, ranges, and number words above ninety-nine are declined. Mixed fractions are read exactly. A document with raised or lowered digits is quarantined, because a footnote sign can turn 5 days into 52. The review before release found 15 of 16 such formats misread, and all of them now have tests. [Clause tests](../tests/test_late_terms.py) |
| Stored quotes are changed between review and approval | The quotes count only for the clause and document hash they came from. The amount is calculated again from the clause at approval, so a changed quote removes the amount and blocks the action. [Red-team tests](../tests/test_red_team.py) |
| A policy client retrieves stale terms or writes into the wrong schema | The reader applies vendor scoping and amendment precedence in one consistent database snapshot. Pgvector ranks only the eligible clause IDs. The benchmark covers date, vendor, and quarantine boundaries and verifies policy roles cannot query ERP data. |
| Dependencies or local weights change unexpectedly | CI Actions use full commit pins. Package lockfiles record hashes. CI audits the locked Python and NuGet packages and scans for committed secrets. The ERP database image is pinned by digest. The benchmark verifies the model registry manifest and model blobs and records the API-reported digest. |
| A browser posts a stale or foreign approval form | Browser decisions require an authenticated cookie, exact origin, and session-bound CSRF token. The store rejects stale proposal hashes and the API rechecks ERP versions. Integration tests exercise CSRF rejection, editor separation, and ERP drift. |
| A model or document includes unrelated secrets in data or error text | The case graph discards raw notes from stored case records. The structured trace API accepts fixed metadata fields and omits prompts, notes, token strings, and addresses. The redaction test exercises this allowlist. |

## Residual risks and future gates

- The ERP trusts the internal executor credential. Native integration tests exercise both the approval path and clean-match policy. Keep the execute token limited to the executor process.
- The current ledger lock serializes all writes. A write on an unrelated invoice can force a fresh match. Live load measurements will determine whether finer-grained versions are appropriate.
- The contract reader can still misread unusual wording. On the held-out invoices, one wrong deduction out of 96 cases reached the review screen. The reviewer sees the clause next to the terms used, and nothing is paid without that approval.
- Contract retrieval uses reviewed synthetic PDFs. The evaluation gate uses bounded synthetic scenarios. Public usage requires the checks in the release limits.
- The native database and local Ollama tools run on loopback with synthetic data. A public deployment would require its own service network, TLS, credential lifecycle, resource isolation, and operating checks.
