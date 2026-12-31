# R11 · pgvector

Reviewed 2026-12-30.

pgvector supports exact nearest-neighbor search and approximate HNSW and IVFFlat indexes. Start with exact cosine ranking on the small contract corpus. Scope eligible clauses by vendor and effective date, and apply supersession within that set before ranking. Use an explicit stable tie-breaker on clause ID for reproducible retrieval. Evaluate recall and precedence before choosing an approximate index. [pgvector v0.8.3 documentation](https://github.com/pgvector/pgvector/tree/v0.8.3)

The candidate `pgvector/pgvector:0.8.3-pg17-bookworm` resolved to `sha256:be400b50812ab2cc908ed78593fda2e51e3b45fe774fa637f1c7b16e68531d95` in the registry. Before adopting it, check the Postgres server patch, extension version, image advisories, and integration results on Linux. [pgvector advisories](https://github.com/pgvector/pgvector/security/advisories) · [PostgreSQL 17.12 release](https://www.postgresql.org/about/news/postgresql-187-1712-1616-1520-1425-and-19-rc-2-released-3442/)

On 2026-12-31, built the PostgreSQL-licensed pgvector 0.8.3 extension from its maintained upstream release at commit `586e7515bafe6912c425164d186d56550657c349`. The upstream advisory endpoint returned no entries at the time of review. On native PostgreSQL 17.12 the extension reported version `0.8.3`. The policy reader and writer both failed to access ERP data. The policy reader could not write policy data, and a database constraint failure during publication rolled back the corpus replacement. [pgvector release](https://github.com/pgvector/pgvector/releases/tag/v0.8.3) · [Policy migration](../../deploy/db/002-policy.sql) · [Benchmark evidence](../benchmarks/retrieval-dev-windows.json)

Exact cosine ranking cleared the spec's recall and amendment-precedence gates. Keep the exact scan for this corpus. The PostgreSQL index on vendor and date narrows the scope before ranking. The benchmark verifies the native extension. Linux container integration remains open.
