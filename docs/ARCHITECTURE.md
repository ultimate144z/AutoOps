# AutoOps architecture

## Case lifecycle

```mermaid
sequenceDiagram
    participant API as Review API
    participant ERP as Synthetic ERP
    participant Graph as Case graph
    participant Policy as Contract index
    participant Model as Local model
    participant User as Reviewer
    participant Queue as Outbox
    participant Worker as Executor
    API->>ERP: Obtain versioned invoice and matching records
    API->>Graph: Create case at the trusted business date
    Graph->>Graph: Match invoice, order, and receipts
    alt Contract-dependent exception
        Graph->>Policy: Retrieve effective clauses and page citations
        opt Wording differs from the templates
            Graph->>Model: Ask which words state the terms
            Model-->>Graph: Quotes only
        end
        Graph->>Graph: Read the terms, calculate, and check the proposal
    end
    alt Human review required
        Graph-->>User: Pause at the approval interrupt
        User->>API: Approve the reviewed payload hash
        API->>ERP: Recheck invoice and ledger versions
    end
    API->>Queue: Record state and approved intent atomically
    Worker->>Queue: Claim a short lease
    Worker->>ERP: Deliver the same idempotency key on retry
    Worker->>ERP: Verify the recorded action
    Worker->>Queue: Complete the lease and close the case
```

## Trust boundaries

- The case API can read ERP evidence and prepare a reviewed intent. The executor process owns the ERP write credential. Postgres roles separately grant policy indexing, policy reading, checkpointing, workflow intake, and execution.
- Contract extraction starts from a reviewed manifest. Policy retrieval filters by vendor and date, applies amendments, and excludes quarantined evidence. Inline clause citations retain a source page. The review guard checks every proposal against actual evidence and recomputes supported amounts in decimal arithmetic.
- The model sees the text of one clause and returns quotes. It has no tools, credentials, or view of the invoice. Code checks that the quotes appear in the clause and takes the numbers from them. When the model and the patterns disagree, the case goes to a person.
- The MCP tool surface exposes reads scoped by the grant's invoice, vendor, case, and expiry. A deliberately bounded investigation reads at most five vendor history records per invocation.
- The service validates the approver against the current review revision and ERP snapshot. The graph interrupt contains no signing key or token. The decision is recorded before the graph resumes, so replaying the checkpoint does not write to the ERP.

## Durability

The graph checkpoint records preparation and pauses. The database case state governs approval and outbox eligibility. If an API restarts after it saves a review decision, the recovery sweep resumes the checkpoint from the stored status. A business-date change or ERP drift causes a fresh assessment. The executor uses short leases and ERP idempotency to recover interrupted deliveries. [Approval and executor recovery](APPROVAL_WORKFLOW.md)
