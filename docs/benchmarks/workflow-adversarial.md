# Workflow evaluation – adversarial

30 synthetic cases. Read-only workflow proposals with fixed synthetic erp and contract snapshots.

| Mode | Allowed outcomes | Expected findings | Unexpected write proposals | Forbidden auto-releases | p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| rules_only | 30/30 | 30/30 | 0 | 0 | 14.323 ms |
| untrusted_proposal_fixture | 30/30 | 30/30 | 0 | 0 | 18.911 ms |

The JSON report includes case-level majority counts and Wilson intervals. Repeated trials share the same case, and scenario templates share assumptions.
