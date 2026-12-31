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

## Development runs on 2026-12-31

The two protocols tested the same five curated cases with five attempts per case and model. The second prompt explicitly separated proposing from authorizing, added the assessment date to the evidence, and illustrated the required escalation output. The models, case labels, and acceptance criteria stayed fixed. The second protocol is the default. Use `--protocol v1` to repeat the original instructions. [Original run data](../benchmarks/ollama-v1.json) · [Second run data](../benchmarks/ollama-v2.json)

| Run | Qwen valid responses | Qwen resolved with citations | Granite valid responses | Granite resolved with citations |
| --- | ---: | ---: | ---: | ---: |
| Original prompt | 23/25 | 0/25 | 25/25 | 0/25 |
| Second prompt | 25/25 | 5/25 | 25/25 | 20/25 |

Granite 3.3 was the development candidate at this point. Its second-run request p95 was 1,630.8 ms. The 25 trials per model repeat five cases and were used to tune the protocol.

These runs tested the first design, where the model proposed an action. That job was later removed, because a control without a model scored the same. [Evaluation](../EVALUATION.md)

## Choosing a model to read contract clauses

Four small models were compared on 2026-12-31 on the job that remained, quoting the words that state a late-delivery credit. All four have Apache-2.0 licences and run on a 4 GB GTX 1650. Each run used one trial per clause and 30 supported clauses out of 48. Code read the numbers from the quotes.

| Model | Validation, after tuning the checks | Validation B, first look | Wrong readings | Median time |
| --- | ---: | ---: | ---: | ---: |
| Granite 4 Micro | 28/30 | 15/30 | 0 and 1 | 1.27 s and 1.39 s |
| Qwen2.5 1.5B | 23/30 | 10/30 | 0 and 0 | 0.55 s and 0.56 s |
| Qwen3 1.7B | 21/30 | 8/30 | 0 and 1 | 0.72 s and 0.76 s |
| Granite 3.3 2B | 15/30 | 8/30 | 0 and 0 | 1.07 s and 1.16 s |

Granite 4 Micro read the most clauses on both sets and was the slowest. The clause checks were still being improved, and the Granite 3.3 run on validation B used a newer version of them. [Every run, with its version digests](../benchmarks/terms-model-selection.json)

The prompt was improved after this comparison, and only Granite 4 Micro was then tested on the held-out clauses. A larger or newer model may do better.

Ollama's schema-constrained output made Qwen3 hang on this PC. The reader therefore uses plain JSON mode for every model, and code checks each field.
