# Publish AutoOps by phase

The owner runs the Git commands. Review your current branch and the staged diff before each commit. Run the phases in order from the repository root. You can publish the branches together after returning.

## M0 · Scaffold and curated data

```powershell
git status --short
git switch -c autoops/m0-setup
git add -- .gitattributes .gitignore .githooks/pre-commit .github/workflows/ci.yml .python-version global.json AGENTS.md AUTOOPS_SPEC.md Makefile docs/BUILD_PLAN.md docs/DECISIONS.md docs/PROGRESS.md docs/research/R13-dotnet.md docs/research/R14-python.md eval/cases/curated tests/__init__.py tests/test_curated_cases.py
git update-index --chmod=+x -- .githooks/pre-commit
git diff --cached --check
git diff --cached --stat
git commit -m "Scaffold AutoOps and curate synthetic invoice cases"
git push -u origin autoops/m0-setup
```

These commands assume the Git index starts clear. Use the GitHub Actions tab to find the run started by opening a pull request. The [progress log](PROGRESS.md) records the remaining acceptance work for M0. [GitHub workflow runs](https://docs.github.com/en/actions/how-tos/monitor-workflows/view-workflow-run-history)

## M1 · Matcher and ERP simulator

Create the next branch from the M0 commit. If you merge M0 first, you can branch from the updated `main` instead.

```powershell
git switch -c autoops/m1-domain
git add -- .github/workflows/erp.yml NuGet.Config deploy/compose.erp.yaml deploy/db/001-erp.sql services/erp-sim services/autoops/autoops scripts/seed_data.py scripts/test_erp.py tests/test_matcher.py tests/test_erp_client.py tests/test_seed_data.py docs/research/R03-three-way-matching.md docs/research/R04-receipt-xml.md
git diff --cached --check
git diff --cached --stat
git commit -m "Implement the deterministic matcher and Postgres ERP simulator"
git push -u origin autoops/m1-domain
```

The GitHub ERP check runs against a disposable Postgres instance. Use the default branch as the pull request base after M0 is merged. Use the M0 branch as the base if you want to review M1 while M0 is still open.

## Local benchmark, validated spikes, and documentation

```powershell
git add -- README.md docs/HANDOFF.md docs/THREAT_MODEL.md docs/WALKTHROUGH.md docs/research/R01-langgraph.md docs/research/R02-mcp.md docs/research/R09-local-inference.md scripts/benchmark_ollama.py tests/test_benchmark.py spikes
git diff --cached --check
git diff --cached --stat
git commit -m "Verify workflow and MCP spikes and add the local model benchmark"
git push
```

The benchmark runner is ready for a verified localhost Ollama process and known model digests. Actual run status belongs in the [progress log](PROGRESS.md).

To repeat the spikes, install the hash-locked requirements into a CPython 3.14.11 virtual environment and point the runner at a verified native PostgreSQL binary directory.

```powershell
python -m pip install --require-hashes --only-binary=:all: -r spikes/requirements.lock
python -m spikes.run --postgres-bin G:\path\to\pgsql\bin
```

M2 research prep is also available as a separate commit once the preceding files are on the branch you want to extend.

```powershell
git add -- docs/research/R10-embeddings.md docs/research/R11-pgvector.md docs/research/R12-pdf-parsing.md
git diff --cached --check
git commit -m "Research local embeddings, pgvector, and contract PDF ingestion"
git push
```
