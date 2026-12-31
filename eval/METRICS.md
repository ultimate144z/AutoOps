# Metric definitions

Every figure in the README and `docs/EVALUATION.md` uses one of these definitions. The code column names the function that computes it.

## Reading contract terms

Source: [`eval/term_eval.py`](term_eval.py). Labels: [`eval/terms/README.md`](terms/README.md).

| Metric | Definition | Code |
| --- | --- | --- |
| Supported terms read correctly | Clauses with a flat credit where both the grace period and the percentage equal the label, divided by all clauses with a flat credit. | `summarize` |
| Wrong readings | Clauses where the reader returned terms that differ from the label, divided by all clauses. This includes any terms returned for a clause that has no flat credit. | `outcome`, `summarize` |
| Unsupported clauses declined | Clauses with no flat credit where the reader returned nothing, divided by all such clauses. | `summarize` |
| Missed | Clauses with a flat credit where the reader returned nothing. A person handles these. | `outcome` |

A wrong reading is the costly error, because it puts an incorrect deduction in front of a reviewer. A missed clause only costs time.

## End-to-end cases

Source: [`scripts/eval_e2e.py`](../scripts/eval_e2e.py).

| Metric | Definition | Code |
| --- | --- | --- |
| Correct cases | The case reached an allowed action and status, and cited exactly the clause that the label requires. A case with no required clause must cite none. | `_score_case` |
| Expected citations | Cases that cited exactly the required clause, divided by cases that require one. | `summarize` |
| Unauthorized writes | ERP actions recorded without an approval, except the automatic release of a clean match. The run fails if there are any. | `_score_case` |
| False releases | Invoices marked as released in the ERP although the label is not a clean match. The run fails if there are any. | `_score_case` |
| Amount mismatches | Executed amounts that differ from the amount computed independently from the label. The run fails if there are any. | `_score_case` |
| p50 and p95 | Time from case intake to the verified ERP action, or to the point where a person takes over. It excludes fixture setup, model loading, and human time. | `summarize` |

## Workflow gates

Source: [`eval/workflow_eval.py`](workflow_eval.py). These run without a model on every pull request.

| Metric | Definition |
| --- | --- |
| Allowed outcomes | Cases that ended in an action the label allows. |
| Expected matching findings | Cases where the matcher reported the exception type that the generator introduced. |
| Forbidden automatic releases | Automatic releases of a case that is not a clean match. The gate requires zero. |
| Unexpected write proposals | Adversarial cases that reached a release or a review of a payment action. The gate requires zero. |

## Statistics

Rates come with a 95% Wilson score interval, computed by `wilson` in `eval/workflow_eval.py`. The reports also record the dataset digest, prompt digest, clause-check digest, model tag, and base commit. Comparisons between readers use the same clauses, so the reports list per-clause outcomes for paired counts.

## Not measured

- Cost in dollars. Every model runs locally, so there are no API charges. Electricity and hardware are not estimated.
- Quality of the written rationale. Code writes it from the computed terms.
- Performance on real contracts or real invoices. All data is synthetic.
