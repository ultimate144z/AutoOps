# Publish AutoOps

The owner runs these commands. The M0 and M1 pull request is already merged, and everything since then is uncommitted.

## Before you publish

1. Start the console and try it. Open `INV-WORDING` to see the model at work, `INV-VARIANCE` for a price difference, and `INV-REVIEW` for a case that needs a person. [How to start it](OPERATIONS.md)
2. Read the [README](../README.md) and the [evaluation](EVALUATION.md).

## Create the branch

Run this from the repository root. The fetch is needed because the local copy of `origin/main` predates the merge.

```powershell
git fetch origin
git switch -c autoops/local-review-release origin/main
git status --short
```

The switch keeps your uncommitted files. If Git refuses, stop there. Nothing will have changed.

## Commit in five groups

The groups give the history a readable order. The tests were run on all of them together, so only the last commit is a tested state.

```powershell
git add -- deploy/db/002-policy.sql docs/benchmarks/retrieval-dev-windows.json docs/research/R10-embeddings.md docs/research/R11-pgvector.md docs/research/R12-pdf-parsing.md eval/retrieval scripts/benchmark_retrieval.py scripts/generate_contracts.py scripts/load_contracts.py scripts/test_erp.py services/autoops/autoops/domain.py services/autoops/autoops/contract_ingest.py services/autoops/autoops/contract_pdf_worker.py services/autoops/autoops/contract_policy.py services/autoops/autoops/embeddings.py services/autoops/autoops/policy_store.py services/autoops/contract-requirements.in services/autoops/contract-requirements.lock tests/test_contract_ingest.py tests/test_contract_policy.py
git commit -m "Add contract ingestion and pgvector retrieval"
```

```powershell
git add -- deploy/db/003-workflow.sql docs/APPROVAL_WORKFLOW.md policy scripts/run_outbox.py scripts/test_approvals.py services/autoops/autoops/approval_store.py services/autoops/autoops/approval_tokens.py services/autoops/autoops/erp_client.py services/autoops/autoops/erp_executor.py services/autoops/autoops/matcher.py services/autoops/autoops/outbox_executor.py services/autoops/autoops/review_policy.py tests/test_approval_tokens.py tests/test_review_policy.py tests/test_seed_data.py
git commit -m "Add signed approvals and a crash-safe ERP executor"
```

```powershell
git add -- deploy/db/004-case-service.sql scripts/capture_review.py scripts/demo_local.py scripts/run_cases.py scripts/run_mcp.py scripts/test_cases.py services/autoops/autoops services/autoops/workflow-requirements.in services/autoops/workflow-requirements.lock tests/test_case_mcp.py tests/test_case_views.py tests/test_contract_terms_workflow.py tests/test_late_terms.py tests/test_late_terms_generated.py tests/test_red_team.py tests/test_telemetry.py tests/test_term_reader.py
git commit -m "Add the case workflow, review console, and contract term reader"
```

```powershell
git add -- docs/benchmarks eval scripts/benchmark_ollama.py scripts/eval_e2e.py tests/test_benchmark.py tests/test_term_eval.py
git commit -m "Evaluate contract reading against a no-AI control"
```

```powershell
git add -- .gitattributes .github .gitleaks.toml Makefile README.md docs pyproject.toml services/autoops/dev-requirements.in services/autoops/dev-requirements.lock
git commit -m "Add quality checks and release documentation"
```

`git status --short` should now print nothing.

## Open the pull request

```powershell
git push -u origin autoops/local-review-release
gh pr create --base main --head autoops/local-review-release --title "Complete the AutoOps local release" --body "Adds contract retrieval, signed approvals, crash-safe execution, the review console, the contract term reader, and the evaluation. Results and limitations are in docs/EVALUATION.md and docs/LIMITATIONS.md."
gh pr checks --watch
```

Wait for all checks. The `Quality and security` workflow is new and has never run on GitHub, so it is the most likely one to need a fix. When everything is green:

```powershell
gh pr merge --merge
git switch main
git pull
```

The `.local` folder and `eval/reports` stay on your computer. Git ignores both.
