# AutoOps progress

## 2026-12-30 · Planning

Read the full specification and appendices. The repository starts with an Apache License 2.0 file and the owner’s specification. Created the root agent instructions, [build plan](BUILD_PLAN.md), and [decision log](DECISIONS.md). Application implementation is pending plan approval.

### Verification

- Probed the Windows toolchain. The Python launcher reported 3.11 and 3.9, the .NET SDK list reported 9.0.321, and Docker Compose reported v2.40.3-desktop.1. These are inventory findings. Supported project versions will be selected during M0.
- The Docker server check could not open the daemon pipe in this session. The WSL list command returned access denied. `make` and `uv` were absent from the command path. During M0, test the local Docker environment and establish the Linux CI path for clean-checkout verification.
- Reviewed the primary references linked in the plan for LangGraph resume semantics, outbox atomicity, scoped MCP access, and CI permissions. Version selection, advisory review, and integration spikes are M0 work.
- Checked the four planning Markdown files for formatting and working local links, and verified that the plan lists all seven milestones in order.

### Next

- Get approval to start M0 under the proposed zero-spend release scope. Prepare the 20 curated synthetic cases before implementation under the approved authorship change.
- Set up the reference toolchain and run the M0 research, spikes, and clean-checkout checks. Verify local model viability and confirm the public repository name at publication.

### Zero-spend planning update

- The owner confirmed Apache License 2.0, authorized changes to the case authorship requirement, and asked for a zero-spend path with owner-run GitHub publication by phase.
- Verified local Ollama API and structured output support from its documentation. Ollama was absent from the command path and the hardware inventory probe returned access denied. A local inference benchmark remains pending. Verified the GitHub documentation for public-repository runner compute and recorded the proposed release scope in the build plan.

## 2026-12-30 · M0 setup, M1 implementation, and local model preparation

The owner approved implementation and a local zero-spend release. No repository publication steps have been run. The workspace retains separate file groups for the owner to publish phase by phase.

### Done

- Wrote 26 curated synthetic cases before application code. The corpus identifies agent authorship and keeps expected labels in evaluation files. Added the pinned SDKs, pre-commit hook, Make target, and GitHub Actions workflows.
- Built the pure Python matcher and a seeded input generator. The matcher evaluates matching against a dated snapshot, including cumulative receipts, returns, reservations, currency and unit differences, duplicates, and inclusive tolerance boundaries.
- Built the ASP.NET Core ERP simulator with locked NuGet restore, Postgres storage, bounded XML and strict JSON ingestion, scoped service credentials, versioned matching snapshots, and action replay. Added the read-only Python client and verified it against the running ERP.
- Prepared the Ollama development benchmark, pinned the two candidate model digests, and verified the portable Ollama 0.40.21 archive on G:. The owner’s installed 0.11.10 version predates a security fix and was not used for inference. The temporary instance that reported its version was stopped.

### Verified

- On CPython 3.14.11, 34 tests passed, covering all 26 curated matcher cases and 300 seeded quantity combinations. The seed command produced 24 ERP records and a separate expected-label file, and rerunning the same command verified the existing dataset.
- On .NET SDK 10.0.405, locked restore completed with transitives audited and the Release build had zero warnings and zero errors.
- Four HTTP boundary tests passed without Postgres. The full suite passed all 13 tests with native Postgres 17.12 on G:, including concurrent replay to one ERP action, competing invoices, drift rejection, exact release amount, read-back after an ERP API restart, malformed input checks, and the actual Python client. These tests exercise the ERP write boundary. The workflow approval and outbox crash demo remains future work.
- The LangGraph spike paused a review in a Postgres checkpoint and resumed it in a separate process using an additive state version. The hashed Python spike lock includes 62 package entries checked against OSV, which reported zero matching advisories at the time of the check.
- The MCP spike used the SDK Streamable HTTP route for a same-case read and rejected a second case for the same vendor, a different vendor, and an unknown invoice. It denied missing, expired, and wrong-audience tokens and matched the pinned read-only tool schema.
- Both Ollama model weights are on G:. The runtime reports the upstream registry digests, and the cached manifests include the matching provenance layer. A monitored inference attempt was stopped when C: dropped to about 456 MiB free. A completed model scorecard is still pending. The runner now writes a per-attempt journal before producing any final scorecard.
- Verified the cumulative handoff source snapshots in isolated G: directories. M0 passed 2 tests, the source through M1 passed 25 tests, and the full source snapshot passed 34 tests. Checked relative Markdown links, planned Git staging paths, CI pins and permissions, and the Compose image digest.

### Storage

- During the first Docker image pulls, C: was constrained. The measured low point was around 70 MiB free. Docker Desktop stores its WSL data disk on C: and the virtual disk file measured 11.08 GiB. The larger Ollama container pull was interrupted and the Docker Linux engine stopped responding to bounded probes.
- Redirected NuGet, Python, native Postgres, and portable Ollama work to G:. Stopped the hung project-only Compose client and temporary Ollama processes. The final C: check showed about 453 MiB available. G: had about 97 GiB available. The unavailable engine prevented a targeted audit of Docker’s shared data for further cleanup.
- The recovery options are to free space on C: and use Docker Desktop’s supported disk relocation setting, or use the verified native G: tools locally and the Linux workflow after phase publication. [Docker Desktop WSL storage](https://docs.docker.com/desktop/features/wsl/)

### Next

- The Linux clean-checkout and Docker integration workflows can run after the owner publishes the phase branches.
- Record the Ollama comparison once C: has more headroom. Follow with a separate held-out evaluation after retrieval, approval, and workflow components exist.
- Continue M2 with contract fixtures, defensible clause extraction and supersession rules, pgvector storage, and the labeled retrieval suite. The embedding, pgvector, and PDF research notes are ready for that work. Approval UI, the durable workflow outbox, and portfolio screenshots and video remain open.

## 2026-12-31 · Merged baseline, storage check, and M2 start

### Done and verified

- Confirmed that PR #1 merged into `main` at `736e779` and that the local source tree matched the merge commit before editing. Both Linux workflows passed on that commit. [Python CI](https://github.com/ultimate144z/AutoOps/actions/runs/52926573032) · [ERP integration CI](https://github.com/ultimate144z/AutoOps/actions/runs/52926573045)
- Implemented the first M2 policy step. The code selects effective clauses for one vendor as of an explicit date, applies amended terms, withholds quarantined text, and detects conflicting amendment chains. Ran 10 focused tests and the full 44-test Python suite with temporary files on G:.
- Rechecked C:, F:, and G:. C: ranged from about 430 to 737 MiB free during the checks, with about 104 GiB free on F: and 97 GiB on G:. The 11.08 GiB Docker virtual disk is shared. Docker's Linux engine did not answer a bounded probe, so the contents could not be attributed to individual projects. The known incomplete AutoOps NuGet download left no temporary file to remove.

### Next and blockers

- Keep Docker Desktop's storage location. Continue developing and testing locally on G:, and use GitHub's existing Ubuntu workflows for container tests. Docker relocation is off the plan because of the owner's prior failure.
- Windows Cleanup recommendations show sizes before removal. The read-only check also found one large file in Downloads of about 3.14 GiB. Moving a personally selected file to F: is a separate storage option. [Windows storage cleanup guidance](https://support.microsoft.com/en-us/windows/experience/storage-filemanagement/free-up-drive-space-in-windows)
- Build the remaining M2 pipeline around the policy selector. PDF generation and quarantine, real embeddings, pgvector persistence, and scored retrieval remain open. The Ollama comparison remains paused while C: has limited headroom.

## 2026-12-31 · Contract retrieval and approval execution

### Verified

- Generated 22 synthetic contracts containing 192 clause records for 15 vendors. Ingestion retains the page and position for usable clauses. It withholds malformed or hidden text and instruction-like amendments. A quarantined amendment still prevents use of the old term that it replaced. [Contract walkthrough](WALKTHROUGH.md)
- Ran the 45-query development retrieval benchmark against real pgvector 0.8.3 in native PostgreSQL 17.12 on G:. Both CPU models passed 44/44 recall@5, 15/15 precedence and vendor-scope checks, and the quarantine check. The recorded MiniLM p95 was 9.97 ms compared with BGE at 19.87 ms. MiniLM is the default. The exact scan clears the conditional gate. [Retrieved clause IDs and timings](benchmarks/retrieval-dev-windows.json)
- Completed two local Ollama benchmark runs. The first prompt yielded zero resolved attempts for both models. With the second prompt, Granite 3.3 2B resolved 20/25 attempts with citations and Qwen2.5 1.5B resolved 5/25. Granite is the next development candidate. The five cases were repeated and used for prompt development. [Both Ollama runs](research/R09-local-inference.md)
- Added a deterministic proposal guard, expiring signed approvals, atomic outbox creation, and a lease-based ERP executor. An abrupt subprocess exit after the ERP write left the intent pending recovery. Restarting the ERP and executor recovered the original action ID and left one ERP action. Other tests covered approval races and replay, edits and prior editors, expiry, rollback, read-only credentials, retry, and stale ERP snapshots. [Approval walkthrough and test command](APPROVAL_WORKFLOW.md)
- The Windows run passed 63 Python unit tests, 13 ERP integration tests, and 9 approval and executor integration tests. All databases and model files used the workspace on G:. The Linux wheel hashes in the CI lock were checked by installing the selected wheels into a separate G: directory. The public GitHub workflows for the new code have yet to run.

### Storage

- C: started at about 1,638 MiB free and the lowest observed sample was about 1,637 MiB. It later rose above 2,250 MiB. The rapid-loss guard did not fire. The PowerShell sampler hit a file-sharing error and was replaced by a Python sampler after a roughly 28-second gap. The Ollama runs had a separate one-second stop guard. Docker storage was left in place.

### Next

- Connect the guarded approval and executor to the case API, authenticated identities, and LangGraph recovery. Add the deterministic auto-release path and the approval UI.
- Integrate the scoped MCP investigation, exercise the full injection and held-out evaluation gates, and complete observability, deployment checks, and portfolio demo assets.
- Publish the changes by phase using the owner-run commands. The M2 and M3 foundation paths are listed in the [Git handoff](HANDOFF.md).

## 2026-12-31 · Case application, local release, and evaluation

### Verified

- Connected the FastAPI review console to the PostgreSQL-backed LangGraph workflow and durable ERP executor. The case records matcher findings, effective clauses, source pages, validation outcomes, approvals, and the ERP action ID. Browser review uses short-lived authentication, origin checks, and a CSRF token. Human financial writes require the reviewed proposal revision.
- Connected the local structured proposal adapter to contract search and added a scoped MCP Streamable HTTP surface. Deterministic code computes the supported late-delivery credit. The integration suite accepts a cited short-pay proposal for the computed amount, then verifies the exact amount in the ERP after an authenticated approval.
- The final local verification covered 72 Python unit tests, 13 ERP integration tests, 9 approval and executor integration tests, and 8 case integration tests. The .NET Release build completed with zero warnings or errors. The case tests cover API restart at the approval gate, stale review rejection, CSRF, separation of duties, and backup and restore of a paused checkpoint. The rules-only smoke used the actual API and executor process entry points.
- The model-assisted smoke passed with pinned Qwen. It used real pgvector retrieval and the scoped MCP server, cited the source page, accepted a human decision, and verified the policy-calculated ERP action. Granite escalated the independent smoke case. Rules-only remains the default. [Model smoke log](benchmarks/workflow-model-smoke.txt)
- Added the rules-only development gate and the adversarial fixture gate to GitHub Actions. The local development gate recovered 117/117 expected findings and passed 108/117 expected decisions. The adversarial suite passed 30/30 expected outcomes in both modes, with zero unexpected write proposals. Checked workflow YAML and full SHA pins. Installed the 75 selected hash-verified Linux wheels on G: to check lock availability. The new Actions workflows await owner publication. [Deterministic dev result](benchmarks/workflow-dev-deterministic.md) · [Adversarial result](benchmarks/workflow-adversarial.md)
- Added case-correlated JSON tracing for stage latency, evidence fingerprints, model and prompt IDs, token counts, and verified ERP actions. The redaction test verifies that raw notes and credentials cannot enter these events. A recorded case joins retrieval, the model response, the queued review, and a verified ERP write. [Verified action trace](benchmarks/workflow-trace-verified.jsonl)

### Evaluation

- Completed two five-trial development comparisons with the pinned local model artifacts. The first application protocol matched the rules-only baseline at 540/585 correct attempts and resolved 0/45 late-credit attempts. The revised evidence-grounded selection protocol reached 585/585 correct attempts, including 45/45 late-credit attempts, with p95 dropping from 22.98 s to 3.23 s. The independent end-to-end runner passed its smoke fixtures. [Evaluation runbook](EVALUATION.md) · [Frozen fingerprint](../eval/heldout-fingerprint.txt)
- The first frozen end-to-end evaluation scored 28/40 in both modes. The model deferred all 12 late-credit cases. The separate frozen follow-up scored 40/40 with Qwen and revised evidence, compared with 28/40 for rules only. It recorded 12/12 expected citations and 24 verified ERP writes, compared with 12 verified writes for rules only. Both runs in both modes recorded zero unauthorized writes, false releases, and amount mismatches. Follow-up p95 was 2.86 s for Qwen and 0.79 s for rules only. These were synthetic cases with automated labels and zero paid API spend. [First results](benchmarks/workflow-heldout-release.md) · [Follow-up results](benchmarks/workflow-heldout-followup.md)

### Owner review

- The owner runs the local demonstration and GitHub publication commands. The new GitHub Actions checks await the branch publication. A public deployment requires a hosting target and owner authorization. Once the owner has tested and approved the finished project, prepare a standalone interactive HTML walkthrough for first-principles learning and interview practice. [Publication and review handoff](HANDOFF.md)

## 2026-12-31 · Handover review

The previous session ended partway through the browser check of the review console. This session reviewed the state of the project. This log is the only project file it changed.

### Verified

- Reran the four local suites on the uncommitted tree: 72 Python unit tests, 13 ERP integration tests, 9 approval and executor tests, and 8 case tests passed.
- Ran a control on the 117 development cases using the same workflow with the model replaced by a rule that takes the first calculated option. It scored 117/117, including 9/9 late-credit cases, compared with 108/117 for rules only. The policy code calculates the late-credit options before the model is called, so the development gain comes from that calculator. The control was a temporary script and has yet to be added to the evaluator. The held-out splits were not run.

### Open

- The browser check has yet to complete. Sign-in passed after the `Referrer-Policy` fix in `case_api.py`. The last edits to `review.css` and the capture script are untested, and `docs/screenshots` does not exist yet.
- The README and evaluation comparison credit the model with the late-credit cases. Add the calculator-only control as a baseline and correct those claims before publication.
- All work after the M1 merge is uncommitted.

### Owner question

- Decide whether to report the calculator-only result as it stands, or first give the model a task that rules cannot do, such as reading contract terms with varied wording, and evaluate it on a new frozen split.

## 2026-12-31 · Contract reading, corrected claims, and release checks

The owner approved finishing the project, including a contract-reading job for the model.

### Done

- Removed the step where the model picked a calculated option, because a control without a model scored the same. The model now reads late-delivery clauses with varied wording. It returns quotes, and code takes the numbers from the clause.
- Built four clause sets with 196 synthetic clauses. AI agents wrote and labelled all of them. The 60 held-out clauses were scored in one session after the design was frozen. [Freeze and session record](../eval/terms/README.md)
- Added fixed patterns without AI as a permanent control in every comparison, and corrected the README and evaluation claims.
- Added lint, type, dependency, and secret checks with a GitHub workflow, metric definitions, interview notes, red-team tests, a demo invoice that needs the model, and a repeatable browser check with new screenshots.

### Results

- Held-out invoices: rules only 60/96, patterns 85/96, patterns with the model 91/96. Wrong deductions proposed were 0, 5, and 1. There were no unauthorized writes, false releases, or amount mismatches. [Evaluation](EVALUATION.md)
- Held-out reading alone: patterns and the second reader both read 30/36 supported clauses. Wrong readings fell from 5 to 1.
- Tuning clauses on the final code: the model read 72/84 supported clauses with no wrong readings. On the second validation set the application scored 75/78 with the model and 76/78 without it. [Tuning scorecards](benchmarks/terms-tuning-final.md)

### Faults found and fixed after the held-out session

- A random tag in the prompt could change the answer to the same clause. The tag now comes from the clause.
- The standard amendment wording was no longer calculated. Rerunning the older frozen sets showed 32/40, and they are back to 40/40.
- The case page labelled local times as UTC and listed the status change before the approval that caused it.

### Verified on the final code

- Passed: 129 unit tests, 13 ERP tests, 9 approval tests, 8 case tests, the 117-case development gate, the 30-case adversarial gate, lint, and type checks. The ERP and approval suites and the gates ran just before the last change, which only affected how event times are displayed.
- Passed: the demo smoke test with and without the model, and the browser check with keyboard sign-in and approval, a narrow screen, and ERP read-back.
- A copy of only the publishable files passed the unit tests, the .NET vulnerability audit, a Release build with no warnings, and the smoke test without the model.
- No known vulnerabilities in the three Python locks. No secrets found in the commits or the project folders.

### Open

- The new GitHub workflows have not run on GitHub.
- No person has checked the clause labels.
- `make` is not installed on this PC, so the Make targets were not run here.

### Next

- The owner tries the console and publishes with the commands in the [handoff](HANDOFF.md).
- The owner asked for the standalone interactive HTML walkthrough before testing and approving the project, so it was built first. It is a private study aid in the ignored `.local` folder and is not part of the publishable files. Its matching rules agree with the Python matcher and routing on 1,800 input combinations, and its late-delivery sums agree on 25,520.
- The owner works through the walkthrough, then tries the local demo and approves or returns the project.

## 2026-12-31 · First GitHub run and two CI fixes

The owner opened the release pull request. The unit checks passed. The ERP workflow failed, and GitHub rejected the quality workflow file.

### Causes and fixes

- Ubuntu's PostgreSQL package puts a Unix socket in `/var/run/postgresql`, which an ordinary account cannot write to, so the native test database did not start. The tests only use TCP, so the launcher now turns the socket off. The failure was reproduced locally with Ubuntu 24.04 and its PostgreSQL 16 package.
- A step in `quality.yml` had an unquoted `:all: `, which is not valid YAML. The step now uses a folded block, and a unit test parses every workflow file.
- A failed database start now prints the server log. The first GitHub log did not contain the reason.

### Verified

- Every step of the three workflows was run on a fresh Linux clone with the fixes and passed: 130 unit tests, 13 ERP tests, 9 approval tests, 8 case tests, both gates, the demo smoke test, lint, types, the secret scan, and the Python and .NET audits. The ERP tests used a native database there, while GitHub uses Docker Compose for that step.
- The same unit, ERP, approval, case, and smoke tests passed on Windows.

### Next

- The owner pushes the fixes and merges when the GitHub checks pass.
