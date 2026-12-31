# R3 · Three-way matching semantics

Reviewed 2026-12-30.

Invoice matching uses the supplier invoice, purchase order, and posted goods receipts. Public accounts-payable documentation distinguishes unit price checks, matching to the relevant product receipts, and invoice totals validation. It describes partial receipts, invoices that draw on more than one purchase order, and item/vendor tolerance overrides. AutoOps uses these domain concepts in a simulated ledger. [Microsoft Dynamics invoice matching overview](https://learn.microsoft.com/dynamics365/finance/accounts-payable/accounts-payable-invoice-matching) · [Microsoft Dynamics three-way policies](https://learn.microsoft.com/dynamics365/finance/accounts-payable/three-way-matching-policies)

The matcher assesses a dated snapshot. It sums accepted receipts and subtracts returns and quantities already reserved for prior invoices. Rejected movements represent goods rejected at intake. They remain visible evidence and never increase the accepted quantity. A second invoice can only use the unreserved balance. Repeated lines on the same invoice share that balance. PO-line unit conversions are explicit and price comparisons use the invoiced unit. The simulator supports four two-decimal currencies and no currency conversion.

Illustrative tolerances include an inclusive 2% unit price boundary, no over-invoice quantity tolerance, USD/EUR/CAD/GBP 0.01 for amount reconciliation, and a 10,000.00 automatic release limit. A vendor override takes priority over an item-class override. The matching module rounds each extension to two decimal places, half up, and compares the invoice total with both computed and stated extensions plus tax and freight. It checks tax against the PO rate and freight against an illustrative per-invoice limit. It does not account for statutory tax, jurisdiction, exchange rates, real payment settlement, or GR/IR clearing.

Late delivery, stated early-payment terms, and rejected goods produce evidence for review. A contract can support a proposed resolution after retrieval and policy validation. The matcher does not apply contract amounts or assume facts from a supplier note.
