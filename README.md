# AutoOps

AutoOps simulates how a manufacturing accounts-payable team handles invoice exceptions. It compares purchase orders, goods receipts, and supplier invoices using decimal arithmetic. Vendor contracts provide evidence for resolving exceptions.

The current implementation covers the ERP simulator, matching engine, synthetic inputs, and a local model comparison runner. Contract retrieval, the approval UI, and the workflow outbox are upcoming milestones. The [progress log](docs/PROGRESS.md) lists verified checks and open acceptance criteria.

```mermaid
flowchart LR
    P[Purchase order] --> E[ERP simulator]
    G[Goods receipt XML] --> E
    I[Supplier invoice JSON] --> E
    E <--> D[(Postgres)]
    E --> S[Versioned matching snapshot]
    S --> M[Python matcher]
    M --> R[Discrepancies and release eligibility]
```

The ERP applies an action only for a caller with the execution credential and the expected invoice and ledger versions. Its database transaction persists the action and replay record together. The Python matcher independently checks prices, quantities, currency, duplicate signals, and reconciliation. The human approval workflow is a later milestone.

## Run the domain checks

Use the pinned [Python version](.python-version) and [.NET SDK](global.json). The default integration suite uses a local Docker engine.

```sh
python -m unittest discover -v
dotnet restore services/erp-sim/ErpSim.csproj --locked-mode
dotnet build services/erp-sim/ErpSim.csproj --no-restore --configuration Release
python scripts/test_erp.py
```

The ERP suite creates an isolated local database with synthetic records and temporary credentials. Pass `--api-only` for HTTP validation checks independent of Postgres. Pass `--postgres-bin` with the path to a verified native PostgreSQL 17.12 binary directory to run the database suite without Docker.

Generate separate ERP inputs and expected labels with `python scripts/seed_data.py --seed 20261230 --cases 24`. The generator writes under the ignored `data/generated/` directory.

## Project notes

- [Follow an invoice through matching](docs/WALKTHROUGH.md)
- [Read the model benchmark protocol](docs/research/R09-local-inference.md)
- [Review the architecture decisions](docs/DECISIONS.md)
- [Review the current threat model](docs/THREAT_MODEL.md)
- [Follow the phase handoff](docs/HANDOFF.md)

AutoOps uses synthetic data and illustrative business rules. [Matching simplifications](docs/research/R03-three-way-matching.md)
