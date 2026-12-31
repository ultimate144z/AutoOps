# AutoOps threat model

## Assets and trust boundaries

The current system protects the integrity of the synthetic ERP ledger, separates read and write roles, and preserves the evidence used to match an invoice. The ASP.NET service validates documents, uses a dedicated non-owner Postgres role, and exposes separate read, ingest, and execute credentials. The Python matcher takes a dated snapshot and treats its text as data. An inference benchmark receives curated synthetic case facts through a loopback service and has no ERP connection.

The approval workflow will add identity, action and amount limits, separation of duties, and approvals bound to the reviewed payload. The paused workflow and case-scoped MCP behavior have separate validation spikes. Their results demonstrate library behavior before integration with the application.

## Implemented controls

| Abuse case | Current control and evidence |
| --- | --- |
| A reader or ingestion client submits a financial action | ERP endpoints require the execution scope. The HTTP suite checks missing credentials and both lower-privilege credentials. |
| A receipt contains a DTD, malformed encoding, an oversized body, or duplicate structural data | UTF-8 decoding, bounded XML and body sizes, DTD prohibition, and strict segment validation reject the document before it reaches the database. The HTTP suite covers these conditions. |
| A caller replays an action or reuses an idempotency key with a new payload | A transaction persists the state update and original ERP action. Exact replay returns the original result. Different payloads using the same key fail. The real-Postgres suite exercises concurrent replay and read-back after restart. |
| A competing invoice or a new receipt changes the case evidence | The simulator locks and advances one ledger version for writes. The executable action references the invoice and ledger versions from the same snapshot, which the ERP checks under the lock. |
| An invoice note claims permission to act | The matcher flags known off-system agreement claims and excludes nonblank notes from automatic release. The model selection runner rejects raw monetary fields in a proposal and exposes no write tool. |
| A compromised read path supplies a different case's records | The Python client validates invoice, vendor, and purchase order scope before creating matcher inputs. The MCP transport spike also denies access across cases, including two cases for the same vendor. |
| Dependencies or local weights change unexpectedly | CI Actions use full commit pins. Package lockfiles record hashes. The ERP database image is pinned by digest. The benchmark verifies the model registry manifest and model blobs and records the API-reported digest. |

## Residual risks and future gates

- The ERP trusts the internal executor credential. The workflow phase must prove that every approved write is linked to a validated authorization decision or deterministic auto-release rule.
- The current ledger lock serializes all writes. A write on an unrelated invoice can force a fresh match. Live load measurements will determine whether finer-grained versions are appropriate.
- PDF ingestion, clause quarantine, contract retrieval and precedence, and the complete injection suite need their own evidence when those components are integrated. The curated benchmark is a model selection exercise.
- The native database and local Ollama tools run on loopback with synthetic data. A public deployment would require its own service network, TLS, credential lifecycle, resource isolation, and operating checks.
