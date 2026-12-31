# Late-term reading: development

| Reader | Supported terms read correctly | Wrong readings | Unsupported clauses declined | p95 |
| --- | ---: | ---: | ---: | ---: |
| template | 0/24 | 0/40 | 16/16 | 0.003 ms |
| patterns | 24/24 | 0/40 | 16/16 | 0.795 ms |
| granite4:micro | 19/24 | 0/40 | 16/16 | 3151.452 ms |
| granite4:micro (its own numbers, unchecked) | 18/24 | 4/40 | 15/16 | 3151.452 ms |
| patterns + granite4:micro (fallback) | 24/24 | 0/40 | 16/16 | n/a |
| patterns + granite4:micro (second reader) | 21/24 | 0/40 | 16/16 | n/a |

A wrong reading is any value that differs from the label, including a value read from an unsupported clause. A clause that is missed or declined goes to a person. Combined rows are calculated from the single-reader results.
# Late-term reading: validation

| Reader | Supported terms read correctly | Wrong readings | Unsupported clauses declined | p95 |
| --- | ---: | ---: | ---: | ---: |
| template | 0/30 | 0/48 | 18/18 | 0.003 ms |
| patterns | 30/30 | 0/48 | 18/18 | 0.851 ms |
| granite4:micro | 28/30 | 0/48 | 18/18 | 3738.739 ms |
| granite4:micro (its own numbers, unchecked) | 24/30 | 6/48 | 18/18 | 3738.739 ms |
| patterns + granite4:micro (fallback) | 30/30 | 0/48 | 18/18 | n/a |
| patterns + granite4:micro (second reader) | 30/30 | 0/48 | 18/18 | n/a |

A wrong reading is any value that differs from the label, including a value read from an unsupported clause. A clause that is missed or declined goes to a person. Combined rows are calculated from the single-reader results.
# Late-term reading: validation-b

| Reader | Supported terms read correctly | Wrong readings | Unsupported clauses declined | p95 |
| --- | ---: | ---: | ---: | ---: |
| template | 0/30 | 0/48 | 18/18 | 0.003 ms |
| patterns | 28/30 | 0/48 | 18/18 | 0.97 ms |
| granite4:micro | 25/30 | 0/48 | 18/18 | 4006.947 ms |
| granite4:micro (its own numbers, unchecked) | 19/30 | 10/48 | 16/18 | 4006.947 ms |
| patterns + granite4:micro (fallback) | 29/30 | 0/48 | 18/18 | n/a |
| patterns + granite4:micro (second reader) | 27/30 | 0/48 | 18/18 | n/a |

A wrong reading is any value that differs from the label, including a value read from an unsupported clause. A clause that is missed or declined goes to a person. Combined rows are calculated from the single-reader results.
