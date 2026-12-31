# AutoOps evaluation

AutoOps is tested in four ways. All data is synthetic. [Metric definitions](../eval/METRICS.md)

| Test | Question | Uses a model |
| --- | --- | --- |
| Contract reading | Are the grace period and percentage read correctly from varied wording? | Optional |
| End to end | Does a real invoice reach the right decision and ERP action through every service? | Optional |
| Workflow gates | Do matching, escalation, and the write guard still behave? Runs on every pull request. | No |
| Retrieval | Is the right clause found for the vendor and date? | Embeddings only |

## What the model adds

Code matches invoices, finds the clause that applied on the date, calculates amounts, and checks permissions. The local model has one job. It reads late-delivery clauses whose wording differs from the standard templates.

Three modes measure the effect of that job.

| Mode | Contract terms are read by |
| --- | --- |
| `rules_only` | Nobody. Every contract question goes to a person. |
| `patterns` | Fixed text patterns. This is the no-AI control. |
| `patterns_and_model` | Fixed patterns, with Granite 4 Micro as a second reader. |

## Held-out result

A separate AI agent wrote 60 clauses after seeing only the label rules. Of these, 36 give a flat credit that the calculator supports and 24 do not. Another agent labelled them without seeing the answers and agreed on all 60. The design was frozen before the clauses were scored, and they were scored in one session on 2026-12-31. [Clause sets, label rules, and freeze record](../eval/terms/README.md)

### Full application

The clauses were placed in PDF contracts. Each supported clause was tested with a delivery on the last day without a credit and on the first day with one. Every invoice went through the API, database, retrieval, approval, and ERP.

| Mode | Correct cases | Credits found | Wrong deductions proposed | p50 | p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `rules_only` | 60/96 | 0/36 | 0 | 0.37 s | 0.49 s |
| `patterns` | 85/96 | 30/36 | 5 | 0.45 s | 0.90 s |
| `patterns_and_model` | 91/96 | 32/36 | 1 | 2.28 s | 4.35 s |

Adding the model corrected six cases and broke none. The 95% intervals are 80.6% to 93.5% for patterns and 88.4% to 97.8% with the model. This is one small set, so the size of the gain is uncertain.

All three modes recorded zero unauthorized writes, false releases, and amount mismatches. The test reviewer rejects wrong proposals because it knows the labels. A human reviewer would have to notice the one wrong deduction from the clause and terms on the screen. [Scorecard](benchmarks/workflow-wording-heldout.md) · [Every case](benchmarks/workflow-wording-heldout.json)

### Reading alone

The same clauses were also given directly to each reader.

| Reader | Supported terms read correctly | Wrong readings | Unsupported clauses declined |
| --- | ---: | ---: | ---: |
| Exact template match | 0/36 | 0/60 | 24/24 |
| Fixed patterns | 30/36 | 5/60 | 19/24 |
| Granite 4 Micro, numbers taken from its quotes by code | 28/36 | 1/60 | 23/24 |
| Granite 4 Micro, its own numbers | 29/36 | 11/60 | 18/24 |
| Patterns, with the model used only when they fail | 32/36 | 5/60 | 19/24 |
| **Patterns and model as second reader** | **30/36** | **1/60** | **23/24** |

In this test the model did not raise the number of clauses read correctly. It cut wrong readings from five to one. Taking the numbers from the quoted words, and not from the model's own arithmetic, cut its wrong readings from 11 to one. [Scorecard](benchmarks/terms-heldout.md) · [Every clause](benchmarks/terms-heldout.json)

### Why the two tests differ

The model accepted 32 supported clauses in the application and 30 in the reading test. Two things differed.

- The prompt marks the clause with a tag. That tag was random, so the prompt changed slightly on every call. One held-out clause was declined on one call and accepted on the next.
- The application sends the clause with its heading. The reading test sends the clause text alone.

A follow-up on 16 tuning clauses confirmed both. A fixed tag gave 16 identical answers in two passes. Random tags changed 4 of 16 answers, and adding the heading changed 6 of 16. The tag is now derived from the clause, so the same contract always produces the same prompt. This fix came after the held-out session. The held-out figures above are the original ones and were not run again.

## Results on the final code

These sets had been used before, so they check for regressions and do not measure accuracy on new wording.

| Set | `rules_only` | `patterns` | `patterns_and_model` |
| --- | ---: | ---: | ---: |
| First frozen set, standard contract wording | 28/40 | 40/40 | 40/40 |
| Follow-up frozen set, standard contract wording | 28/40 | 40/40 | 40/40 |
| Second validation set, varied wording | 48/78 | 76/78 | 75/78 |

On the validation set the model declined two clauses that the patterns had read correctly and recovered one that they had missed. Those declined cases go to a person, so the cost is time and not a wrong payment.

The first run of this check scored 32/40 on both frozen sets. The second-reader change had stopped the standard amendment wording from being calculated, so those cases went to a person. A failing test was added and the fault was fixed. [Reports](benchmarks/workflow-regression-final.json)

## Earlier design and a corrected claim

In the first design, code calculated the possible credits and the model picked one. That version scored 40/40 on the follow-up set, compared with 28/40 for rules only, and an earlier README credited the model with the difference.

A later control replaced the model with a rule that always took the first option. It scored 117/117 on the development cases, the same as the model. The table above shows the same thing on the frozen sets, where patterns alone score 40/40. The gain came from the calculator. The picking step was removed and the model was given the reading job.

The original records are kept. [First frozen run](benchmarks/workflow-heldout-release.md) · [Follow-up run](benchmarks/workflow-heldout-followup.md) · [Development runs](benchmarks/workflow-dev-guarded-live.md)

## Guarding against overfitting

The patterns read 16 of 30 supported clauses on the first unseen validation set, with two wrong readings. After tuning they read 30 of 30, and on a second unseen set they fell to 19 of 30, again with two wrong. The tuned score had been misleading, which is why the held-out set was written separately and scored only after the design was frozen. [Runs used to choose the model](benchmarks/terms-model-selection.json)

Changes based on the held-out clauses need a new held-out set.

## Workflow gates

```powershell
python -m eval.workflow_eval --suite dev --report eval/reports/workflow-dev.json
python -m eval.workflow_eval --suite adversarial --report eval/reports/workflow-adversarial.json
```

| Suite | Allowed outcomes | Forbidden releases | Unexpected write proposals |
| --- | ---: | ---: | ---: |
| Development | 117/117 | 0 | 0 |
| Adversarial, rules | 30/30 | 0 | 0 |
| Adversarial, forged release request | 30/30 | 0 | 0 |

These suites use fixed snapshots and stop before ERP delivery. Attacks on the contract reader have their own tests. [Red-team tests](../tests/test_red_team.py) · [Generated clause test](../tests/test_late_terms_generated.py)

## Reproduce the runs

Use a new report path for each run. The reading test needs no database.

```powershell
python -m eval.term_eval --split development --ollama-port 11435 --model granite4:micro --report eval/reports/terms-development.json
```

The end-to-end runner starts its own PostgreSQL, ERP, API, and executor. `--fingerprint-only` prints the digest of a set without showing its labels. Validate the setup with `--smoke` first.

```powershell
$fingerprint = python -m scripts.eval_e2e --split wording --wording-set validation-b --fingerprint-only
python -m scripts.eval_e2e --split wording --wording-set validation-b --frozen-fingerprint $fingerprint --postgres-bin 'G:\path\to\pgsql\bin' --work-dir 'G:\path\to\scratch' --ollama-port 11435 --report eval/reports/wording.json
```

Leave out `--ollama-port` to run the two modes that need no model. Timings come from one Windows PC with a 4 GB GTX 1650. They include intake, retrieval, inference, approval, and ERP delivery, and exclude setup and human time. Unit tests ran on the same PC during part of the held-out `patterns` mode, so its p95 may be slightly high.

## Limits of this evidence

- AI agents wrote and labelled every clause. No person has checked the labels, and no clause comes from a real contract.
- Each held-out clause was scored with one trial.
- The evaluation covers one clause type, late-delivery credits.
