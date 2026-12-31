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

If an authorized workflow later sends a resolution, the ERP checks the matching snapshot version. A second delivery of the same action returns the first result using its idempotency key. A changed request with that same key returns a conflict. The portfolio demo will pair this behavior with a durable approval and an executor restart test.
