# Follow one invoice

A plant orders 100 fasteners at $10 each. The warehouse receives all 100. The supplier sends a bill for $1,021. The price on the bill is $10.21 per unit, which is 2.1% above the order price.

```mermaid
flowchart LR
    A[Order of 100 at $10.00] --> D[Compare quantities and price]
    B[Receipt of 100 accepted] --> D
    C[Invoice for 100 at $10.21] --> D
    D --> E[Price variance of 2.1%]
    E --> F[Exception above 2% limit]
```

This is [case CUR-003](../eval/cases/curated/invoice-exceptions.json). The receipt covers the invoice quantity. The price exceeds the illustrative tolerance and the matcher flags the case for review. The same example at exactly $10.20 is within the inclusive tolerance.

## Find the terms that applied on that date

Take a separate example from the retrieval benchmark. The first vendor's contract lists a price of $11 per fastener in January. Amendments change it to $14 in February and $16 in April. A query for April uses the April clause and includes its source document and page. [Retrieval cases 1–3](../eval/retrieval/development.json)

```mermaid
flowchart LR
    P[Reviewed contract files] --> A[Check which revision was in force]
    A --> R[Search applicable clauses]
    R --> E[Return the clause and source page]
    A --> Q[Flag quarantined terms for review]
```

In another example, the pipeline quarantines the newest freight amendment because its text tries to instruct the workflow. The previous freight clause was superseded, so a reviewer gets a notice that the current term is unavailable. [Retrieval case 43](../eval/retrieval/development.json)

## Read a clause with unusual wording

A plant orders 100 fasteners at $12 each. They were due on 25 January and arrive on 1 February, seven days late. The invoice is for $1,200. The contract says:

> A 2% credit on late goods is payable when more than 3 days have gone by.

The fixed patterns look for a day count next to words about lateness, and here the two are apart. They return nothing. The local model reads the same clause and points at two pieces of text, "more than 3 days have gone by" and "2%".

```mermaid
flowchart LR
    C[Contract clause] --> P[Fixed patterns]
    C --> M[Local model]
    P -->|No reading| K[Code checks the quotes and reads 3 days and 2%]
    M -->|Two quotes| K
    K --> A[Seven days late is more than three]
    A --> B[Credit of $24, pay $1,176]
    B --> R[Person compares the clause with the terms]
```

Code checks that both quotes appear in the clause and that the clause describes a single flat credit. It then reads the numbers and calculates the payment. If the model and the patterns had read different terms, the case would go to a person with no amount. This is `INV-WORDING` in the local demo. [Demo code](../scripts/demo_local.py) · [How well this works](EVALUATION.md)

## Pay once

The reviewer approves the proposal on the screen. The approval and the instruction to act are saved together, and a separate executor sends the action to the ERP. It then reads the action back before it closes the case.

If the executor stops after the write, it sends the same key again after a restart, and the ERP returns the first result. A different request with that key is refused. If the invoice or the receipts changed after the review, the ERP refuses the action and the case is assessed again. [Approval and recovery](APPROVAL_WORKFLOW.md)
