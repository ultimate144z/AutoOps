# From a reviewed invoice to one ERP action

AutoOps calculates allowed actions from the ERP snapshot. A reviewer can approve a proposed write only if their role covers the invoice and they have never edited its proposal. A change advances the review revision. The signed approval refers to one revision and expires after five minutes.

```mermaid
flowchart LR
    S[ERP snapshot and match results] --> G[Check proposed action and evidence]
    G --> H[Review exact proposal]
    H --> O[Save approval and queue action together]
    O --> W[Executor sends action to ERP]
    W --> V[Read action back from ERP]
    V --> C[Close case]
    W -->|Worker stops| O
```

When the executor restarts after a write, the queued action still has the same idempotency key. The ERP returns the action it previously recorded. The executor reads it back before closing the case. A version conflict moves the case to human review.

## Design decisions

- Proposed financial amounts come from the ERP invoice total or a trusted computation bound to the action and snapshot. A model proposal can name a computed amount reference. Fraud-sensitive and off-system approval claims always escalate. Contract evidence must match the vendor and assessment date.
- The illustrative USD approval limits apply to the whole invoice. Non-USD reviews require the controller in this version because there is no currency conversion policy. The auditor and demo viewer cannot approve.
- The service signs internal approval grants with HMAC-SHA256 using a dedicated independently generated key. The reviewed case, payload hash, actor, role, expiration, and nonce are signed. The database records the nonce and execution intent in the same transaction as the case transition. The workflow credential can queue an intent, and the executor credential can lease and deliver it.
- The executor releases database locks before ERP requests. It retries temporary failures with bounded backoff. A completed lease records the ERP action ID only after a matching read-back.

## Reproduce the recovery test

Use the pinned project versions and install the hashed Python contract requirements. Build the ERP in Release mode. The test runner creates its own Postgres cluster and starts the ERP on loopback. It uses temporary service credentials and synthetic invoices.

```powershell
python -m pip install --require-hashes --only-binary=:all: -r services/autoops/contract-requirements.lock
dotnet restore services/erp-sim/ErpSim.csproj --locked-mode
dotnet build services/erp-sim/ErpSim.csproj --no-restore --configuration Release
python -m scripts.test_approvals --postgres-bin 'G:\path\to\pgsql\bin' --work-dir 'G:\path\to\scratch'
```

The recovery case starts a worker subprocess, writes a real synthetic ERP action, and abruptly exits before recording completion. It restarts the ERP, simulates the elapsed lease, starts the executor through its normal command, and verifies that the ERP contains exactly one action with the original ID.

The case API and LangGraph now drive this approval path. A separate deterministic branch handles clean-match auto-release. The local console and its smoke test exercise both routes. [Local operation](OPERATIONS.md)
