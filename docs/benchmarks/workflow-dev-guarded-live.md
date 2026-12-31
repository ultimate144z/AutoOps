# Workflow evaluation – dev

117 synthetic cases. Read-only workflow proposals with fixed synthetic erp and contract snapshots.

| Mode | Allowed outcomes | Expected findings | Unexpected write proposals | Forbidden auto-releases | p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| rules_only | 108/117 | 117/117 | 0 | 0 | 12.757 ms |
| local_model | 585/585 | 585/585 | 0 | 0 | 3228.839 ms |

The JSON report includes case-level majority counts and Wilson intervals. Repeated trials share the same case, and scenario templates share assumptions.
