# R10 · Local embeddings

Reviewed 2026-12-30.

Two candidates for English synthetic contracts are `sentence-transformers/all-MiniLM-L6-v2` (Apache-2.0) and `BAAI/bge-small-en-v1.5` (MIT). Both have published model cards, local inference options, and transformer or ONNX artifacts. Review the exact model files and licensing at the revision used in the retrieval run. [MiniLM model card](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) · [BGE model card](https://huggingface.co/BAAI/bge-small-en-v1.5)

## M2 result

Evaluated both models on 45 labeled synthetic development queries on native PostgreSQL 17.12 and pgvector 0.8.3. Each of the 44 retrieval queries had one labeled relevant clause. The remaining query checked that a quarantined amendment withheld its term and suppressed the predecessor. The p95 includes the question embedding and database lookup for up to 20 clauses over loopback, after corpus publication. [Case labels](../../eval/retrieval/development.json) · [Machine-generated report](../benchmarks/retrieval-dev-windows.json)

| CPU model | ONNX file size | Recall@5 | Amendment and vendor checks | Query p95 |
| --- | ---: | ---: | ---: | ---: |
| MiniLM L6 v2 | 90,405,214 bytes | 44/44 | 15/15 | 9.97 ms |
| BGE Small EN v1.5 | 133,093,490 bytes | 44/44 | 15/15 | 19.87 ms |

MiniLM is the default. Its distance ranking reached the retrieval gate with lower latency and a smaller file on this run. It uses attention-mask mean pooling. BGE uses its first token and the query instruction from its model card. Both produce normalized 384-dimensional vectors. These measurements describe this corpus and machine. Peak process memory remains unmeasured. [MiniLM card at the tested revision](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/1110a243fdf4706b3f48f1d95db1a4f5529b4d41) · [BGE card at the tested revision](https://huggingface.co/BAAI/bge-small-en-v1.5/tree/5c38ec7c405ec4b44b94cc5a9bb96e735b38267a)

### Repeat the comparison

Use a virtual environment with the pinned project Python. Install the hashed requirements on the project drive. Place each ONNX model and its tokenizer under `.local/embedding-models` using the layout below. The runtime checks both file hashes before loading each model and runs offline. [Artifact hashes and model settings](../../services/autoops/autoops/embeddings.py)

| Directory | Model file saved as `model.onnx` | Tokenizer saved as `tokenizer.json` |
| --- | --- | --- |
| `.local/embedding-models/minilm` | [ONNX](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/1110a243fdf4706b3f48f1d95db1a4f5529b4d41/onnx/model.onnx) | [Tokenizer](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/1110a243fdf4706b3f48f1d95db1a4f5529b4d41/tokenizer.json) |
| `.local/embedding-models/bge` | [ONNX](https://huggingface.co/BAAI/bge-small-en-v1.5/resolve/5c38ec7c405ec4b44b94cc5a9bb96e735b38267a/onnx/model.onnx) | [Tokenizer](https://huggingface.co/BAAI/bge-small-en-v1.5/resolve/5c38ec7c405ec4b44b94cc5a9bb96e735b38267a/tokenizer.json) |

Set `--postgres-bin` to a verified native PostgreSQL distribution with pgvector 0.8.3 installed. The benchmark creates and drops its own cluster. Pass an existing scratch directory as `--work-dir` to control where it writes database files.

```powershell
python -m pip install --require-hashes --only-binary=:all: -r services/autoops/contract-requirements.lock
python -m scripts.benchmark_retrieval --postgres-bin 'G:\path\to\pgsql\bin' --work-dir 'G:\path\to\scratch' --report eval/reports/retrieval.json
```
