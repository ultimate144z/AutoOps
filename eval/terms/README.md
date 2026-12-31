# Late-delivery term reading cases

These cases test whether a reader can turn a late-delivery clause into the two numbers the calculator needs. The wording varies from clause to clause. All text is synthetic.

## Label rules

A clause is **supported** when it grants one flat percentage credit on the price of the late goods once a delivery is late by a stated number of calendar days. Its label holds two values.

- `grace_days` is the largest whole number of days late that still earns no credit. "More than 4 days late" gives 4. "Five or more days late" and "from the fifth day of delay" also give 4. "Any late delivery" gives 0. A week is 7 days and a fortnight is 14.
- `credit_pct` is the percentage as a decimal string. "One and a half percent" gives `"1.5"` and "50 basis points" gives `"0.5"`.

Every other clause is **unsupported**. Its `terms` value is `null`, and `reason` is one of these codes.

| Reason | Meaning |
| --- | --- |
| `accrual` | The credit grows with time, such as a rate per day or per week. |
| `tiered` | Different percentages apply to different delays. |
| `fixed_amount` | The credit is a sum of money. |
| `business_days` | The delay is counted in business or working days. |
| `discretionary` | The credit is optional, negotiated, or needs a separate agreement. |
| `no_credit` | The clause gives no credit for late delivery. |
| `other_basis` | The percentage applies to something other than the late goods, such as the whole order. |
| `conditional` | The credit depends on a fact outside the delivery dates, such as the cause of the delay. |
| `missing_value` | The number of days or the percentage is absent or is given in another document. |

Numbers that are unrelated to the credit, such as a notice period, can appear in either kind of clause. They do not change the label.

## File format

Each file is a JSON array. Every entry has `id`, `text`, `terms`, and `reason`. Supported entries have a `null` reason. Clause text has 1 to 4 sentences and at most 400 characters.

```json
[
  {"id": "EX-01", "text": "Goods arriving more than 3 days late carry a 2% credit on their price.",
   "terms": {"grace_days": 3, "credit_pct": "2"}, "reason": null},
  {"id": "EX-02", "text": "The supplier credits 1% of the price of late goods for each day of delay.",
   "terms": null, "reason": "accrual"}
]
```

## Splits

| File | Clauses | Author | Use |
| --- | ---: | --- | --- |
| `development.json` | 40 | The agent that wrote the reader | Tuning |
| `validation.json` | 48 | An independent agent that saw only this page | Scored once unseen, then used for tuning |
| `validation-b.json` | 48 | A second independent agent that saw only this page | Scored once unseen, then used for tuning and for choosing the design |
| `heldout.json` | 60 | A third independent agent. A fourth agent labelled the clauses without seeing the answers and agreed on all 60. | One scoring session after the design was frozen |

All four authors are AI agents. No person has checked the labels, and the clauses are not taken from real contracts.

## Held-out procedure

The held-out clauses are scored in one session after the design is frozen. The session has two parts. `eval.term_eval` scores the readers. `scripts.eval_e2e --split wording --wording-set heldout` then puts the same clauses into PDF contracts and runs invoices against them through the database, retrieval, approval and ERP. Nothing in the reader, the checks or the prompt may change between the parts. Results are published whatever they show, and later tuning needs a new held-out set.

Design frozen on 2026-12-31, before the session:

- Fixed patterns read every clause. Granite 4 Micro (`granite4:micro`) is the second reader. It can stop a reading, and its quotes are used when the patterns have no reading. Code takes every number from the clause.
- Clause checks `late_terms.py`, SHA-256 `fcb38c984f2a9f4d65a3fe071f007699a06031453fc278e659866a67a0548a64`
- Prompt and examples, SHA-256 `87436e6707baf3b228231a4e97324c87d040cfa65bfce3b822f46e76ffe7819f`
- Model manifest `sha256:89962fcc75239ac434cdebceb6b7e0669397f92eaef9c487774b718bc36a3e5f`
- Held-out clauses, SHA-256 in `heldout-fingerprint.txt`

## Session record

The session ran on 2026-12-31 on the frozen versions above. The reading report was written at 14:58 UTC and the end-to-end report at 15:04 UTC. [Reading report](../../docs/benchmarks/terms-heldout.json) · [End-to-end report](../../docs/benchmarks/workflow-wording-heldout.json) · [Discussion](../../docs/EVALUATION.md)

Two changes followed. Neither was tuned on the held-out clauses, and the set was not scored again.

- `term_reader.py` now derives the prompt tag from the clause. The tag had been random, which could change the answer to the same clause. The prompt digest is unchanged.
- `settlements.py` reads the two standard template wordings directly again. No held-out clause uses either wording. The clause checks digest is unchanged.

The held-out set has now been used. Changes to the reader need a new one before any new accuracy claim.
