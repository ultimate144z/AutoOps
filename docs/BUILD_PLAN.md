# AutoOps build plan

Status as of 2026-12-30. The owner approved the zero-spend local release and phase-by-phase handoff. The milestone estimates and original success criteria come from the [build specification](../AUTOOPS_SPEC.md). The [progress log](PROGRESS.md) records which checks have run.

## What the system does

AutoOps compares a purchase order, goods receipts, and a supplier invoice in a simulated manufacturing ERP. Code checks quantities, prices, totals, and tolerances. A clean invoice within the configured limit follows a deterministic release path. For an exception, a reviewer can see the discrepancies and the proposed action with its supporting contract clauses. Contracts supply terms for resolving exceptions. A financial action based on a model proposal requires an authorized reviewer’s approval of that exact action.

```mermaid
flowchart TD
    A[Purchase order, goods receipts, supplier invoice] --> B[Deterministic match]
    B -->|Clean and within limit| C[Release under policy]
    B -->|Review required| D[Prepare evidence and a proposal]
    E[Applicable vendor contract clauses] --> D
    D --> F[Validate action, amounts, and evidence]
    F -->|Financial action| G[Authorized human review]
    F -->|Escalate or draft| H[Reviewer queue or saved draft]
    G -->|Approved| I[Durable write queue]
    C --> I
    I --> J[ERP records the action once]
    J --> K[Read back the result and record it]
```

## Milestones and acceptance evidence

| Phase | Build | Verify before marking complete |
| --- | --- | --- |
| M0 · Setup · 3–4 h | Reproducible Python and .NET toolchains, repo scaffold, Make targets, local pre-commit checks, and pinned CI. Research R1, R2, R9, R13, and R14. | Prepare 20 curated synthetic cases under the approved authorship change, run `make test` from a clean checkout on the reference toolchain, and run restart and scoped MCP spikes for the planned integrations. Document which tests exist at this stage. |
| M1 · Domain core · 8–10 h | ASP.NET Core ERP simulator, Postgres migrations, JSON invoices, IDoc-style XML receipts, idempotent actions, Python client, seeded data generator, and pure matcher. | Verify all golden and property cases, including decimal boundaries, receipt returns, partial deliveries, duplicate and concurrent invoices, unit conversion, and currency. Check OpenAPI compatibility, malformed XML handling, and replay against real Postgres. |
| M2 · Contract retrieval · 8–10 h | Synthetic PDFs and amendments, isolated parsing and quarantine, clause chunks, local embeddings, and pgvector. | Test vendor and effective-date boundaries, amendment precedence, and quarantine. Measure recall@5 on at least 40 labeled queries. Apply the spec’s conditional retrieval upgrade only if the report triggers it. |
| M3 · Workflow and approval · 10–12 h | One typed LangGraph workflow, FastAPI and server-rendered queue and case pages, a local model adapter, bounded read-only MCP tools, policy guard, approval and outbox, and ERP read-back. | Exercise every graph route and failure path with a deterministic model double. Cover auto-release, approval, rejection, escalation, role limits, separation of duties, edits, stale approvals, concurrent approvals, restart recovery, paused-thread upgrades, and denied cross-case and cross-vendor reads. Verify exactly one durable ERP action at each recoverable crash point after approval. Check keyboard use and narrow layouts in the approval UI. |
| M4 · Evaluation · 10–12 h | Rules-only baseline, generated development cases, frozen held-out cases, adversarial and retrieval suites, scorecard, and CI gates. | Run deterministic checks in PRs and measured local inference trials at zero provider spend. Report accuracy, variance, intervals, cost, and latency. Require zero unauthorized writes, zero successful forbidden injection effects, 100% amount correctness, and at least 99% schema validity as defined in the evaluation protocol. |
| M5 · Local operations · 6–8 h | Redacted OpenTelemetry traces and metrics, Docker Compose, backups, rollback, and a local read-only demo. | Verify the read-only role, release smoke tests, backup restore, rollback, kill switch, and replay labeling. Run write and recovery smoke tests against an isolated synthetic dataset. |
| M6 · Portfolio evidence · 4–6 h | Recorded held-out run, README, architecture and owner walkthrough diagrams, threat model, OWASP mapping, limitations, interview notes, and demo capture. | Run the release checklist from a clean checkout, verify the demo and screenshots reflect the running system, and trace every README claim to a test, recorded demo, or reproducible scorecard. Run the three additional defensive checks in M6 and add coverage for their expected behavior. |

The phase estimates are planning ranges. Record the test command or CI run, result, and remaining blockers in the [progress log](PROGRESS.md) as work lands. For a failing acceptance check, capture the failure, fix it, and rerun the affected checks before marking the phase complete. Escalate changes to success criteria, scope cuts, and slips beyond 20% of a milestone’s time budget through the owner decision process.

## Design checks to settle early

- **One durable approval path.** Make approval consumption, the case transition, and the outbox insert atomic in Postgres. The LangGraph checkpoint records workflow progress. Replaying a node must recover the existing outbox intent. Spike the interrupt and restart behavior with the selected release before relying on it. [LangGraph interrupt documentation](https://docs.langchain.com/oss/python/langgraph/interrupts) · [Microsoft’s transactional outbox pattern](https://learn.microsoft.com/en-us/azure/architecture/databases/guide/transactional-out-box-cosmos)
- **Version check at the ERP write.** Approval-time validation catches drift early. The ERP transaction must also enforce the precondition at commit and atomically persist the action and its idempotency record. Verify a retry after the ERP commits and before the executor records the result. Test two invoices competing for the same received quantity, since an invoice-level lock covers one invoice at a time.
- **Inputs for amounts.** Decide and document rounding, tolerance precedence, receipt movements, receipt and invoice history eligibility, and overlapping exception rules in M1. Validate and normalize any contract terms used in arithmetic through the deterministic policy layer. Route ambiguous terms without a validated amount to human review.
- **Credentials and case scope.** Run the executor with its own credential and database permissions. Validate tool access against the authorized case and vendor, including a different case for the same vendor. The hosted model receives only the context assembled by the workflow. Test that model outputs, resume inputs, and tool arguments cannot grant privileges. [MCP security guidance](https://modelcontextprotocol.io/docs/2026-07-28/tutorials/security/security_best_practices)
- **CI and public demo.** Pin verified Actions commits and verify package advisories and image digests before use. Keep deterministic gates independent of provider access. Protect live jobs with separate credentials and enforce spend limits across retries, fallback calls, and concurrent requests. Test the read-only demo role at the API and data boundaries. [GitHub Actions secure use](https://docs.github.com/en/actions/reference/security/secure-use)

## Evaluation and evidence

- Prepare at least 20 curated synthetic cases before implementation, using Appendix A for the shape. Record agent authorship and store the cases separately from any owner-authored cases. Cover ordinary mismatches as well as contract ambiguity, fraud escalation, and mixed exceptions. Include the facts, expected exception and permitted outcome, and required evidence where applicable.
- Keep generated labels outside the runtime workflow. Review 20% of the generated development set and record the reviewer. Identify any agent-only review in the scorecard. Freeze held-out fixtures with a separate seed and templates, then log each authorized run. Produce release results using the recorded commit, prompt hashes, model IDs, seed, and trial counts.
- The baseline uses the same matcher and templated resolutions for deterministic cases, and escalates the rest. Run at least five live trials per LLM case on the development set. Define metric denominators before the live run, and account for the dependence of repeated trials from the same case when comparing the two workflows. Report where rules alone are sufficient.
- Tie the scorecard to machine-readable results and the exact run. Derive security and durability evidence from persisted ERP actions and audit records. Keep early results, missing credentials, and failed checks visible in the progress log. The release checklist stays open until its evidence exists.

## Decisions to schedule

| When | Owner input |
| --- | --- |
| M0 approval | The owner approved the zero-spend release, the start of implementation, and agent-authored cases in place of the owner case requirement. |
| M0 | Confirm the public repository name before publication. Apache License 2.0 is confirmed and the owner currently has no hosted API access. |
| If a hosted model is added | Confirm account eligibility and quota for a free tier and use the agreed secrets mechanism. The current spend limit is $0. |
| Before the held-out set is frozen | Confirm whether a second person can help adjudicate it. |
| If a hosted deployment or hosted telemetry is added | Confirm the free services, supported quotas, credentials, TLS domain if applicable, and deployment authorization after reviewing the options. |

## Approved zero-spend release

- Run the ERP, Postgres, workflow, and approval UI locally. Keep the matcher, approval, recovery, and evaluation gates. Use a deterministic model double for repeatable CI tests. Test a small local model through Ollama on the available machine before choosing it for measured inference. Label recorded outputs as replay and record measured inference separately. [Ollama local API](https://docs.ollama.com/api/introduction) · [Structured outputs](https://docs.ollama.com/capabilities/structured-outputs)
- Prepare Compose and deployment instructions, local traces, a recorded demonstration, screenshots, and a public README with reproduced results. The local demo is the initial release criterion for S6. A hosted TLS deployment and two hosted model providers are later milestones if eligible free services and access are confirmed.
- Preserve M0–M6 as ordered handoff points with the changes, test results, and exact review and publish commands for each phase. The owner runs the GitHub publication steps. Once public, standard GitHub-hosted CI runners are available without compute charges. [GitHub Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions)
