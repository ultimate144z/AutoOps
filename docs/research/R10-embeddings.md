# R10 · Local embeddings

Reviewed 2026-12-30.

Two candidates for English synthetic contracts are `sentence-transformers/all-MiniLM-L6-v2` (Apache-2.0) and `BAAI/bge-small-en-v1.5` (MIT). Both have published model cards, local inference options, and transformer or ONNX artifacts. Review the exact model files and licensing at the revision used in the retrieval run. [MiniLM model card](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) · [BGE model card](https://huggingface.co/BAAI/bge-small-en-v1.5)

Run the same labeled vendor- and date-scoped queries across both candidates. Record model revision, file hashes, process memory, latency, recall@5, amendment precedence, and required query formatting. Choose the embedding model once the retrieval set and resource measurements exist.
