# Late-term reading: heldout

| Reader | Supported terms read correctly | Wrong readings | Unsupported clauses declined | p95 |
| --- | ---: | ---: | ---: | ---: |
| template | 0/36 | 0/60 | 24/24 | 0.001 ms |
| patterns | 30/36 | 5/60 | 19/24 | 0.975 ms |
| granite4:micro | 28/36 | 1/60 | 23/24 | 3923.659 ms |
| granite4:micro (its own numbers, unchecked) | 29/36 | 11/60 | 18/24 | 3923.659 ms |
| patterns + granite4:micro (fallback) | 32/36 | 5/60 | 19/24 | n/a |
| patterns + granite4:micro (second reader) | 30/36 | 1/60 | 23/24 | n/a |

A wrong reading is any value that differs from the label, including a value read from an unsupported clause. A clause that is missed or declined goes to a person. Combined rows are calculated from the single-reader results.
