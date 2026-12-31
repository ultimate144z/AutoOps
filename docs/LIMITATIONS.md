# Release limits

## Contract reading

- The model reads one kind of clause, late-delivery credits. It supports one flat percentage on the price of late goods after a number of calendar days. Daily rates, tiers, fixed sums, business days, and conditions go to a person.
- On 96 held-out invoices, the application with the model still proposed one wrong deduction and missed four of 36 credits. A reviewer has to compare the clause with the terms shown before approving. [Results](EVALUATION.md)
- The model is not always a gain. On a second set of clauses it declined two that fixed patterns had read correctly and recovered one that they had missed.
- It adds about two seconds to a typical contract case on the test PC and about 3.5 seconds at p95.

## Evidence

- All invoices, contracts, and vendors are synthetic. AI agents wrote and labelled the evaluation clauses, and no person has checked the labels.
- The held-out clauses were scored with one trial each. The prompt tag was made repeatable after that session, and the held-out set was not run again.
- The code has not been tested on real contracts or real invoices.

## Scope

- Credits are calculated only when an invoice has one line, is in USD, has no tax or freight, and its receipts match the billed quantity. Other cases go to a person.
- Freight, tax, payment windows, and revised prices have no calculator.
- PDF ingestion accepts text-only files in the project's own layout. It does not read scans.
- The ERP simulator keeps one version number for the whole ledger. A write to another invoice can force a pending case to be assessed again.

## Deployment

- The release runs on one computer over loopback. There is no public hosting, TLS setup, or deployment automation.
- Traces are local JSON records. There is no hosted collector or retention policy.
- No load test has been run.
