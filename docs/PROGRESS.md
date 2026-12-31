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
