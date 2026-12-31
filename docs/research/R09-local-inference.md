# R9 · Local model selection

Reviewed 2026-12-30.

The owner approved a zero-spend release with local model comparisons. Ollama exposes JSON-schema constrained generation on the local chat endpoint. The benchmark will compare the same synthetic development cases across pinned model digests and record valid structured responses, allowed and supported actions, resolved cases, abstentions, latency, and token counts. It will record every attempted response. The first benchmark is a model selection screen. A rules-versus-model application scorecard and a frozen held-out dataset belong to later evaluation work. [Local inference API](https://docs.ollama.com/api/introduction) · [Structured outputs](https://docs.ollama.com/capabilities/structured-outputs) · [Chat response metrics](https://docs.ollama.com/api/chat)

The installed Windows executable reported 0.11.10. That predates the fix for CVE-2026-7482. The portable Windows release 0.40.21 was downloaded to the project drive and verified against the official SHA-256 because Docker's virtual disk is on the space-constrained system drive. For the comparison, bind it to loopback, keep model files and logs on the project drive, and disable cloud inference. [NVD advisory](https://nvd.nist.gov/vuln/detail/CVE-2026-7482) · [Ollama v0.40.21](https://github.com/ollama/ollama/releases/tag/v0.40.21)

Qwen2.5 1.5B Instruct and Granite 3.3 2B Instruct are the first candidates. Their published Apache-2.0 model licenses and smaller quantized variants fit the intended test. The scorecard will determine how the candidates perform on invoice resolution. [Qwen2.5-1.5B-Instruct](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct) · [IBM Granite 3.3 2B Instruct](https://huggingface.co/ibm-granite/granite-3.3-2b-instruct)

The official tag manifests were fetched on 2026-12-30. With these two models loaded on a local Ollama instance listening at port 11435, run the experiment as follows.

```powershell
python scripts/benchmark_ollama.py --model-store '.local/ollama-portable/models' --model 'qwen2.5:1.5b@sha256:65ec06548149b04c096a120e4a6da9d4017ea809c91734ea5631e89f96ddc57b' --model 'granite3.3:2b@sha256:07bd1f170855240f9e162bf54ea494a8bc1c73d8cbd1365d7fccbeb7d2504947'
```

The runner defaults to five trials per curated contract case per model. Ollama can append the original registry manifest as a provenance layer when caching a model. With `--model-store`, the runner checks that the wrapper contains exactly the pinned registry manifest and verifies each configuration and layer blob before inference. It records the registry, stored, and API-reported digests. Reports are written under `eval/reports`. The run manifest and attempt journal preserve results from interrupted trials. A completed run also emits a final scorecard. Document the run, environment, and limits before using a scorecard figure in public material.
