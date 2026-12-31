# Security control mapping

This mapping connects selected OWASP risks to implementation controls and local tests. [OWASP Top 10 for LLM Applications](https://genai.owasp.org/llm-top-10/) · [OWASP Top 10 for Agentic Applications](https://genai.owasp.org/resource/owasp-top-10-for-agentic-applications-for-2026/)

| Risk | AutoOps control | Evidence |
| --- | --- | --- |
| LLM01:2025 Prompt Injection | Invoice notes never reach the model. A contract clause enters as marked evidence, and the model can only return quotes from it. Code takes the numbers from the clause, and the guard checks every action. | [Red-team tests](../tests/test_red_team.py) · [Adversarial workflow report](benchmarks/workflow-adversarial.md) |
| LLM02:2025 Sensitive Information Disclosure | The scoped read server validates audience, invoice, vendor, and expiry. Logging accepts only fixed metadata fields. | [Case-isolation tests](../tests/test_case_mcp.py) · [Trace redaction test](../tests/test_telemetry.py) |
| LLM03:2025 Supply Chain | Python wheels, GitHub Actions, and local model artifacts have recorded pins and hashes. CI audits Python and NuGet packages and scans for secrets. | [Dependency decisions](DECISIONS.md) · [Quality workflow](../.github/workflows/quality.yml) · [Model verification](research/R09-local-inference.md) |
| LLM04:2025 Data and Model Poisoning | PDF ingestion verifies a reviewed manifest, scans for unsafe layout and instruction-like content, and quarantines the document. | [PDF tests](../tests/test_contract_ingest.py) |
| LLM05:2025 Improper Output Handling | The model's reply must have exactly the expected fields, types, and sizes. Amounts are recalculated in decimal arithmetic, and HTML is escaped. | [Reader tests](../tests/test_term_reader.py) · [Proposal guard tests](../tests/test_review_policy.py) · [Review integration](../scripts/test_cases.py) |
| LLM06:2025 Excessive Agency | The model has no tools and proposes no actions. The executor is the only service with the ERP write token, and it consumes approved, durable intents. | [Crash recovery and scope tests](../scripts/test_approvals.py) |
| LLM08:2025 Vector and Embedding Weaknesses | Vendor eligibility, effective dates, and amendment precedence restrict the rows before cosine ranking. | [Retrieval report](benchmarks/retrieval-dev-windows.json) |

See the [release limits](LIMITATIONS.md) before expanding beyond local synthetic cases.
