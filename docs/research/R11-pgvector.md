# R11 · pgvector

Reviewed 2026-12-30.

pgvector supports exact nearest-neighbor search and approximate HNSW and IVFFlat indexes. Start with exact cosine ranking on the small contract corpus. Scope eligible clauses by vendor and effective date, and apply supersession within that set before ranking. Use an explicit stable tie-breaker on clause ID for reproducible retrieval. Evaluate recall and precedence before choosing an approximate index. [pgvector v0.8.3 documentation](https://github.com/pgvector/pgvector/tree/v0.8.3)

The candidate `pgvector/pgvector:0.8.3-pg17-bookworm` resolved to `sha256:be400b50812ab2cc908ed78593fda2e51e3b45fe774fa637f1c7b16e68531d95` in the registry. Before adopting it, check the Postgres server patch, extension version, image advisories, and integration results on Linux. The native PostgreSQL 17.12 toolchain used for the ERP tests does not verify the vector extension. [pgvector advisories](https://github.com/pgvector/pgvector/security/advisories) · [PostgreSQL 17.12 release](https://www.postgresql.org/about/news/postgresql-187-1712-1616-1520-1425-and-19-rc-2-released-3442/)
