# Cache Implementation Prompt

Read `CACHE_IMPLEMENTATION_PLAN.md` and inspect the current repository before making changes.

Implement the caching system in the existing architecture, prioritizing:

1. Query embeddings in `app/policies/embeddings.py`.
2. Validated rerank results in `app/policies/rerank.py`.
3. Validated, grounded policy answers in `app/agent/answering.py`.
4. Defer retrieval/catalog/PDF metadata caching until reliable company-scoped policy revision invalidation exists.

Requirements:
- Reuse existing cache utilities where possible; avoid unnecessary dependencies.
- Start with bounded TTL-based in-memory caching for a single process. Use Redis only if the actual deployment has multiple workers/replicas and shared caching is necessary.
- Use the cache keys, TTLs, tenant isolation, and invalidation rules in the plan.
- Deduplicate concurrent identical cache misses where practical.
- Never let a cache hit bypass authentication, authorization, credit charging/refunds, or audit logic.
- Never cache personal HR answers, authentication/identity checks, balances/ledger data, mutations, audit events, failed provider responses, or semantically similar questions.
- Do not reuse old provider-token usage or billing records. Rebuild citations against current retrieval matches.
- Add or update automated tests for cache hits/misses, TTL expiry, invalidation, tenant isolation, prompt/model changes, citation correctness, and billing/audit behavior on cache hits.
- Keep changes focused and compatible with the current codebase.

First report the files you intend to change and any assumptions. Then implement the changes, run the relevant tests, and report exactly what changed, test results, and any remaining risks. Do not claim a test passed unless you ran it.
