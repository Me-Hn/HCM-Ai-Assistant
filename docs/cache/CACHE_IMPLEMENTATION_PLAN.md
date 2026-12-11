# Cache Implementation Plan

## Objective
Reduce unnecessary Gemini/LLM calls, latency, and provider cost without bypassing authentication, authorization, credit accounting, or audit requirements.

## Current chat flow
Classification → credit charge → company-scoped policy search → optional Gemini rerank → Gemini grounded answer → audit.

Implement caching below the tool runner/provider-call layer. A cache hit must not skip request-level security, billing, or audit logic.

## Implementation priorities

### 1. Query embeddings — highest priority
- Location: `app/policies/embeddings.py`, around `embed_texts`.
- Extend the existing 256-entry process-local cache to cover every embedded query, including rewritten and multi-query searches.
- Key: exact query text + task type + embedding model + dimensions.
- TTL: 7 days; use a bounded LRU.
- Model or dimension changes must naturally produce a cache miss.

### 2. Gemini rerank results
- Location: `app/policies/rerank.py`, around `rerank`.
- Cache the validated candidate ordering, not an unvalidated provider response.
- Key: exact question + ordered candidate text hashes + model + prompt version.
- TTL: up to 24 hours.
- Candidate, model, or prompt changes must produce a cache miss.

### 3. Grounded policy answers
- Location: `app/agent/answering.py`, around `generate_grounded_answer`.
- Cache only validated answers supported by retrieved policy passages.
- Key must include company/tenant, resolved question, ordered passage-content hashes or source versions, model, prompt version, and generation settings.
- TTL: up to 24 hours, subject to policy freshness requirements.
- Rebuild citations from current retrieval matches rather than blindly replaying stale citation metadata.
- Never reuse a previous request's provider-token usage or billing record.

### 4. Retrieval and policy metadata — later
- Location: `app/policies/service.py` and policy indexing/reindex flows.
- Consider caching company-scoped retrieval results, policy catalog metadata, and parsed PDF metadata after the LLM-call caches are working.
- TTL: 2–5 minutes only when cache keys include a company-scoped policy-index revision.
- Increment the revision on policy activation and reindex. Draft uploads must invalidate relevant policy-list/catalog caches.

## Cache backend
- Start with bounded, TTL-based in-memory caches if deployment uses a single agent process.
- Move to Redis when multiple workers or replicas need shared entries and consistent invalidation.
- Do not add Redis as a new dependency unless the deployment topology requires it.

## Correctness, security, and operations
- Keep authentication, permissions, credit charge/refund, and audit execution on every request, including cache hits.
- Scope all policy-derived cache entries by company/tenant.
- Hash sensitive values in cache keys where practical; do not log raw sensitive prompts or policy content.
- Bound memory usage and expose cache hit/miss metrics without logging sensitive payloads.
- Deduplicate concurrent identical cache misses (single-flight) so simultaneous requests do not trigger duplicate Gemini calls.
- Do not cache authentication checks, `/me` verification, credit balances or ledger entries, personal HR answers, mutations, audit events, failed provider responses, or answers to merely similar questions.
- Browser chat history in session storage is not a substitute for a server-side answer cache.

## Suggested rollout
1. Inspect existing cache utilities and tests; preserve working behavior.
2. Add/extend embedding caching and tests.
3. Add rerank caching and tests.
4. Add grounded-answer caching and tests, including tenant isolation and citation correctness.
5. Add policy revision-based invalidation before caching retrieval/catalog data.
6. Measure provider-call reduction, cache hit rate, latency, and memory usage.

## Acceptance criteria
- Identical eligible requests reuse cached provider results.
- Different tenants, policy revisions, candidate sets, prompts, models, or generation settings do not incorrectly share entries.
- Cache hits still execute current authentication, permission, billing, and audit paths.
- Failed or unsupported answers are not cached.
- TTL expiry and invalidation are covered by automated tests.
- Cache size is bounded and concurrent identical misses are deduplicated.
