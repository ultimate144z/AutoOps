# AutoOps

When a supplier's invoice does not match the order, the delivery, or the contract, someone has to work out why and decide what to pay. AutoOps handles those exceptions for a simulated manufacturing company. It compares the documents, finds the contract clause that applied on the date, and proposes an action with its evidence. A person approves it, and the system carries it out in the ERP once.

![An invoice under review with its matching evidence, contract terms, and proposed deduction](docs/screenshots/review-approval.png)

## Where AI is used

Code does the matching, the arithmetic, and the permission checks. A small local model, Granite 4 Micro, reads late-delivery clauses that differ from the standard contract wording. It quotes the words that state the terms, and code takes the numbers from those words.

The test used 60 unseen synthetic clauses in PDF contracts and 96 invoices.

| Contract terms are read by | Correct cases | Credits found | Wrong deductions proposed | p95 |
| --- | ---: | ---: | ---: | ---: |
| Nobody, every contract question goes to a person | 60/96 | 0/36 | 0 | 0.49 s |
| Fixed text patterns, no AI | 85/96 | 30/36 | 5 | 0.90 s |
| Patterns, with the model as a second reader | 91/96 | 32/36 | 1 | 4.35 s |

Fixed patterns do most of the work. The model mainly catches clauses that the patterns misread, and it adds a few seconds. No run made an unauthorized payment action. AI agents wrote and labelled the clauses, and nobody has checked the labels by hand. [Method and all results](docs/EVALUATION.md) · [Limits](docs/LIMITATIONS.md)

## How it works

```mermaid
flowchart LR
    D[Order, receipts, and invoice] --> E[(ERP simulator)]
    E --> M[Matcher]
    M -->|Clean match| X[Outbox]
    M -->|Late delivery or freight| V[(Contract clauses in pgvector)]
    V --> R[Read terms with patterns and a local model]
    R --> G[Calculate and check the proposal]
    M -->|Other mismatch| G
    M -->|Unclear or risky| H
    G --> H[Person reviews]
    H -->|Approved| X
    X --> W[Executor]
    W --> E
```

- **Exact approvals.** An approval covers one revision of one proposal. If the proposal or the ERP data changes, the approval no longer works. Anyone who edited the proposal cannot approve it.
- **Safe restarts.** A test kills the worker straight after it writes to the ERP. After the restart there is still exactly one ERP action. [Recovery test](docs/APPROVAL_WORKFLOW.md)
- **Separate access.** Only the executor holds the ERP write credential. The model has no tools and cannot write anything. [Threat model](docs/THREAT_MODEL.md)
- **Dated contracts.** Search only covers clauses in force for that vendor on that date. Both embedding models found the right clause in the top five for all 44 development queries that had one. [Retrieval benchmark](docs/research/R10-embeddings.md)

Built with Python, FastAPI, LangGraph, MCP, PostgreSQL with pgvector, and Ollama. The ERP simulator is written in C# with ASP.NET Core.

## Run it

You need the pinned [Python](.python-version) and [.NET SDK](global.json), and PostgreSQL 17 binaries. These commands install the locked packages, build the ERP, and start the review console with sample invoices.

```powershell
python -m pip install --require-hashes --only-binary=:all: -r services/autoops/contract-requirements.lock -r services/autoops/workflow-requirements.lock
dotnet restore services/erp-sim/ErpSim.csproj --locked-mode
dotnet build services/erp-sim/ErpSim.csproj --no-restore --configuration Release
python -m scripts.demo_local --postgres-bin 'G:\path\to\pgsql\bin' --work-dir 'G:\path\to\scratch'
```

Choose three passwords when asked, open the printed address, and sign in as `manager`. Add `--ollama-port 11435` to include contract search and the model. That also needs pgvector, the MiniLM files, and `granite4:micro` in a local Ollama. [Setup guide](docs/OPERATIONS.md)

## Test it

```powershell
python -m unittest discover
python scripts/test_erp.py --postgres-bin 'G:\path\to\pgsql\bin'
python -m scripts.test_approvals --postgres-bin 'G:\path\to\pgsql\bin' --work-dir 'G:\path\to\scratch'
python -m scripts.test_cases --postgres-bin 'G:\path\to\pgsql\bin' --work-dir 'G:\path\to\scratch'
```

`scripts/test_erp.py` uses Docker when `--postgres-bin` is left out. GitHub Actions also runs lint, type checks, dependency audits, and a secret scan.

## Documentation

- [Follow one invoice from start to finish](docs/WALKTHROUGH.md)
- [Architecture and trust boundaries](docs/ARCHITECTURE.md)
- [Evaluation](docs/EVALUATION.md) and [metric definitions](eval/METRICS.md)
- [Threat model](docs/THREAT_MODEL.md) and [OWASP mapping](docs/OWASP_MAPPING.md)
- [Operations](docs/OPERATIONS.md) and [limits](docs/LIMITATIONS.md)
- [Decision log](docs/DECISIONS.md)

All invoices, contracts, and vendors are synthetic, and the business rules are illustrative. [How the matching is simplified](docs/research/R03-three-way-matching.md)

Licensed under [Apache 2.0](LICENSE).
