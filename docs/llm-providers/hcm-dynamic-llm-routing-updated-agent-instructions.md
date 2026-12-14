# Codex Agent Instructions: Company-Level Dynamic LLM Configuration and Routing

## Objective

Implement a **company-level Dynamic LLM Configuration and Routing System** for the HCM AI Assistant.

The Product Owner / authorized platform Admin must be able to configure, for each company:

1. A model for **Simple** requests.
2. A model for **Medium** requests.
3. A model for **Complex** requests.
4. One **Fallback** model to use when the selected primary model/provider cannot handle the request because of a provider or configuration failure.

At runtime, a lightweight classifier estimates request complexity. The routing engine then selects the model assigned to that complexity tier for the request's company.

The implementation must support different provider/model combinations for different companies, protect tenant isolation, keep provider credentials secure, and record which model actually handled each request.

**This is an implementation task, not just a design review.** Inspect the existing code first, then implement the smallest complete change that fits the current architecture. Do not stop after reporting findings unless a genuine blocker prevents implementation.

---

## 1. Inspect the Existing Project First

Before editing files, inspect and trace:

- The current chat/request lifecycle, from incoming question to LLM invocation.
- Existing task-type classification and model-routing logic.
- Provider integrations, adapters, and supported model configuration.
- Company/tenant data models and authorization checks.
- Existing Product Owner/Admin screens and APIs.
- Existing secret storage or encryption utilities.
- Current usage, token, credit, and audit logging.
- Existing tests and mock provider infrastructure.

Identify what is already implemented and reuse it. In particular, do not create a second routing engine if one already exists.

After the inspection, proceed with implementation. Keep the changes focused and explain any project-specific constraint in the final report.

Do not assume that a provider, model ID, API route, database, or file path exists. Follow the current repository's conventions.

---

## 2. Target Configuration Model

Keep **provider credentials** separate from **model assignments**.

### A. Provider credentials

An authorized Product Owner / platform Admin should be able to add a provider connection for a specific company. For example:

- Provider: Groq
- API key: entered through a secure password-style field
- Optional display name: `Company A Groq`
- Connection status: configured / tested / needs attention

Other providers, such as Gemini or OpenAI, should be supported where existing provider adapters allow them.

A provider connection contains the credentials needed to call that provider. It is not itself a model assignment.

**Do not create four separate API-key fields for Simple, Medium, Complex, and Fallback.** One configured provider connection may be reused by multiple model assignments. This avoids entering and storing the same provider key repeatedly.

### B. Model assignments

Each company must have these four assignment slots:

| Slot | Purpose | Example |
|---|---|---|
| Simple | Straightforward questions | Groq / configured lightweight model |
| Medium | Requests requiring moderate synthesis or reasoning | Groq or another configured model |
| Complex | Requests requiring substantial reasoning or multi-step analysis | Gemini or another configured strong model |
| Fallback | Backup when the selected primary model/provider fails | OpenAI or another eligible model |

Each assignment should reference:
- A provider connection belonging to the same company.
- A model identifier supported by that provider.
- Only those optional generation settings the existing system safely supports.

The same provider connection may be assigned to multiple slots, and different providers may be used for different slots.

The UI should allow the Admin to select from that company's saved provider connections and enter or select a model ID. Validate that the selected provider supports the configured model where provider metadata or validation APIs are available.

### C. Company isolation

All provider connections and model assignments must be scoped to a company.

A request from Company A must never read or use:
- Company B's provider connection.
- Company B's API key.
- Company B's model assignments.
- Company B's fallback configuration.

Derive the company scope from trusted authentication/session context on the backend. Never trust a frontend-supplied company ID without checking the caller's authorization.

### D. Credential ownership

For this task, follow the current product's authorization model: the authorized Product Owner / platform Admin configures provider credentials for each company. Do not introduce a separate company self-service / BYOK workflow unless it already exists in the repository.

Keep the credential model flexible enough that a future BYOK workflow can be added without redesigning model assignments.

---

## 3. Admin Configuration Experience

Implement or update the existing Admin UI and backend APIs so an authorized Product Owner can:

1. Select a company.
2. Add a provider connection by choosing a provider and entering its API key.
3. Test the provider connection before or after saving.
4. See saved connections without exposing their secrets.
5. Assign a model to Simple, Medium, Complex, and Fallback.
6. Save and update the company's routing configuration.
7. See clear validation or connection errors.

### UI requirements

- Use a password-style input for API keys.
- Mask saved credentials. Never return the complete key to the browser after saving.
- Provide a **Test Connection** action with a clear success/failure result.
- Show which provider/model is assigned to each tier.
- Make it clear when a tier is not configured.
- Prevent assignment of a provider connection that belongs to another company.
- Follow the existing UI design system and patterns.

### API requirements

- Enforce Admin authorization server-side.
- Validate provider names, model IDs, required fields, and company ownership.
- Never accept a raw secret back from the frontend merely to display an existing connection.
- Never expose stored API keys in normal GET/list responses.
- Return safe metadata such as provider, display name, masked key suffix if appropriate, and connection status.

Do not create duplicate or parallel APIs if equivalent endpoints already exist. Extend existing endpoints where appropriate.

---

## 4. Credential Security

Treat provider API keys as secrets.

Requirements:

- Encrypt credentials at rest using the project's existing secret-management/encryption mechanism.
- If no mechanism exists, implement the smallest secure server-side encryption approach consistent with the project's deployment model. Keep the encryption key outside source control and outside the database, such as an environment-provided master key or supported secret manager.
- Never store plaintext API keys in ordinary application tables, logs, analytics, audit events, frontend state after submission, or error messages.
- Never commit real API keys or test credentials.
- Never expose keys through API responses, debug output, exception traces, or client-side bundles.
- Restrict credential read/decrypt operations to the backend provider invocation path and authorized credential-management operations.
- Validate configuration at startup and fail safely when the encryption key or required secret configuration is missing.

If the project already has a secure secret-management solution, use it rather than introducing another one.

---

## 5. Complexity Classifier

Use a **lightweight, rule-based classifier** for the initial implementation. It is ordinary application code, not a pretrained model and not another LLM call.

The classifier must return a structured result, at minimum:
- `complexity`: `simple`, `medium`, or `complex`.
- `reason`: a short machine-readable or human-readable reason.
- Any confidence/score only if useful and supported by the existing design.

Starting guidance:

| Complexity | Typical request | Default assignment |
|---|---|---|
| Simple | Direct factual question, basic policy lookup, short answer | Simple model |
| Medium | Multi-part question, comparison, synthesis across several retrieved items | Medium model |
| Complex | Multi-step reasoning, substantial analysis, complex workflow reasoning, or long-form synthesis | Complex model |

Use useful signals such as:
- Number of sub-questions.
- Number of reasoning or processing steps.
- Need to compare or synthesize multiple sources.
- Requested analysis depth.
- Whether a multi-step workflow or substantial synthesis is required.

Do not classify solely by message length. A long, straightforward question may be simple; a short question may be complex.

Important behavior:
- Questions with the same task type may have different complexity.
- A simple `policy_question` should be able to use the Simple model.
- A complex `policy_question` should be able to use the Complex model.
- Existing task types such as `policy_question`, `long_summary`, and `workflow_reasoning` should be reused where appropriate, but task type must not automatically override complexity unless an explicit product rule requires it.

Keep rules centralized, explainable, deterministic, and unit-testable. Do not introduce model training, a new ML service, or an LLM-based classifier for this task.

---

## 6. Runtime Routing Flow

Implement this flow in the existing chat/answer path:

1. Authenticate the user and establish the trusted company/tenant context.
2. Receive the user request and determine its task type using existing logic.
3. Classify request complexity as Simple, Medium, or Complex.
4. Load that company's routing configuration and validate its eligibility.
5. Select the assigned model for the classified tier.
6. Resolve the referenced provider connection securely on the backend.
7. Invoke the selected provider/model.
8. If a qualifying provider failure occurs, attempt the company's configured Fallback model, subject to the rules below.
9. Record the actual provider/model used, classification, routing reason, and outcome.
10. Return the normal response through the existing chat flow.

The classifier, routing engine, and provider integration should remain separate responsibilities:

- **Classifier:** estimates request complexity.
- **Routing engine:** applies company configuration and policy to choose a model.
- **Provider adapter:** sends the request to the selected provider.

Do not put provider-selection logic inside system prompts or individual business tools.

Do not hard-code Groq, Gemini, OpenAI, or specific model IDs into the routing rules. Provider selection must come from the company's saved configuration.

---

## 7. Fallback Behavior

The Fallback slot is one backup model for the company. It is **not** a fifth complexity level and must not be used only when all three primary tiers fail globally.

Use the fallback when the model selected for the current request cannot serve that request because of a qualifying provider/configuration failure.

Examples:
- Simple request selects Groq; Groq times out; attempt configured Fallback.
- Medium request selects its assigned model; provider returns a rate-limit response; attempt configured Fallback.
- Complex request selects Gemini; provider is temporarily unavailable; attempt configured Fallback only if the fallback model is allowed for complex requests.

### Fallback eligibility

- The fallback connection must belong to the same company.
- It must be configured, usable, and allowed by that company's plan and routing policy.
- It must be capable enough for the current request tier.
- Do not silently send a complex request to a clearly inadequate fallback model.
- If the fallback is not eligible or is also unavailable, return a controlled error using the existing error-handling conventions.
- Do not recursively call the fallback or create an unbounded retry chain.

The Admin configuration should make fallback capability explicit. Reuse an existing capability/routing policy if one exists. Otherwise, implement a minimal field or validation rule to indicate the tiers a fallback model is allowed to serve. Do not assume every fallback model can handle every tier.

### Failure handling

Qualifying failures may include:
- Timeouts.
- Temporary network/service failures.
- Provider 5xx responses.
- Rate limiting (for example, HTTP 429).
- Provider authentication/configuration failure, where appropriate: do not retry the same invalid credential repeatedly; record the configuration problem and attempt fallback once if policy permits.

Do not trigger fallback for:
- Invalid user input.
- User authorization failures.
- Tenant/plan permission denials.
- Business-rule validation failures.
- Tool/business-operation errors unrelated to provider availability.

Use a small, explicit retry limit. Avoid retry storms and excessive latency. If retrying the primary provider, use bounded retry/backoff and make the limit configurable or centralized.

**Side-effect safety:** Provider fallback must not cause a write action, workflow, leave submission, payroll operation, or other business side effect to execute twice. Keep tool execution idempotent and separate from model response retries. Do not replay already-committed business actions merely because a later model call failed.

---

## 8. Missing or Invalid Configuration

Handle incomplete configuration deliberately.

- If the selected tier has no model assigned, do not silently use another company's model or credentials.
- Use an existing approved platform default only if the current product explicitly supports one and its tenant/security policy permits it.
- Otherwise return a clear, controlled configuration error and record it for Admin visibility.
- If the provider connection is missing, invalid, or belongs to another company, reject it before provider invocation.
- If no eligible fallback exists, do not invent one.

Provide an Admin-facing indication when a company is missing a required tier assignment or has a provider connection that needs attention.

---

## 9. Usage, Credits, Audit, and Monitoring

Integrate with the project's existing usage/credit/audit system. Do not build a duplicate accounting system.

For each request, record available fields such as:

- Company/tenant ID.
- Request/correlation ID.
- User ID or existing actor reference.
- Task type.
- Classified complexity.
- Classification reason.
- Selected primary tier.
- Actual provider and model used.
- Whether fallback was attempted and whether it succeeded.
- Fallback reason.
- Provider outcome/status.
- Latency.
- Input/output token usage and estimated provider cost, when returned by the provider.
- Credits charged, using the existing credit-pricing rules.

Important:
- Credit pricing must remain controlled by the existing credit system. Do not change pricing rules as part of this task.
- Record the model that actually generated the successful answer, not just the initially selected model.
- Never log API keys, full authorization headers, or sensitive employee content.
- Avoid storing full prompts/responses in audit logs unless explicitly allowed by current security policy.
- Ensure the Product Owner/Admin can inspect which model handled a request and why, using the existing monitoring/dashboard design where available.

---

## 10. Testing Requirements

Add/update automated tests using mocked provider adapters. Tests must not require real API keys or incur live provider charges.

At minimum, test:

### Configuration and security
1. Admin can add a provider connection for an authorized company.
2. Saved credentials are encrypted and are never returned in API responses.
3. Test Connection reports success/failure without exposing the key.
4. A connection can be reused by more than one tier.
5. A connection from Company B cannot be assigned to Company A.
6. A Company A request cannot read Company B's configuration or credentials.
7. Unauthorized users cannot create, update, test, or view provider connections.

### Classification and routing
8. Simple request selects the company's Simple assignment.
9. Medium request selects the company's Medium assignment.
10. Complex request selects the company's Complex assignment.
11. A simple and complex question with the same task type can select different models.
12. Long-but-simple and short-but-complex cases are covered.
13. Changing a company's assignment changes routing without code changes.
14. Different companies can have different provider/model assignments.
15. Existing task-based routing tests continue to pass or are updated with a clear explanation.

### Fallback
16. Primary provider timeout triggers eligible fallback.
17. Rate limiting triggers eligible fallback.
18. A provider 5xx failure triggers eligible fallback.
19. Invalid credentials do not cause repeated retries of the same primary connection.
20. Fallback is not used when it is not permitted for the request's complexity.
21. Fallback failure returns a controlled error without recursion.
22. Non-provider business/authorization errors do not trigger fallback.
23. Retry limits are enforced.
24. A fallback attempt does not duplicate a committed business side effect.

### Monitoring and regression
25. Logs/audit record the actual successful provider/model.
26. Fallback reason and outcome are recorded.
27. Token/credit accounting remains consistent with existing behavior.
28. Existing chat, tools, and provider integrations are not regressed.

Also test missing tier configuration, invalid model IDs, and provider test-connection failures.

Run the relevant test suite and report exactly:
- Which commands were executed.
- Which tests passed.
- Which tests failed.
- Which tests could not run, and why.

Never claim a test passed if it was not executed. Clearly distinguish mocked integration tests from live provider tests.

---

## 11. Performance and Operational Constraints

- Classification must be lightweight and add minimal latency.
- Do not call an LLM solely to choose another LLM.
- Load only the current company's routing configuration.
- Avoid fetching/decrypting unrelated company credentials.
- Avoid repeated classification or configuration lookup within one request lifecycle.
- Use bounded timeouts and retries.
- Do not add Redis, a new database, a message queue, or other infrastructure unless the existing implementation genuinely requires it.
- Follow existing caching patterns if present, but ensure configuration updates invalidate or refresh the relevant company configuration safely.

---

## 12. Non-Goals

Do not:

- Rewrite the entire LLM/provider integration architecture.
- Hard-code provider names, API keys, or model IDs into source code.
- Store one duplicate API key for every tier when a reusable provider connection can be referenced.
- Allow the model to select its own provider through an unrestricted prompt.
- Use a pretrained classifier or another LLM call for initial complexity classification.
- Let routing bypass company isolation, authorization, plan permissions, or credit limits.
- Change the existing credit-pricing model.
- Replay side-effecting business tools during fallback.
- Add unrelated infrastructure or refactor unrelated modules.
- Remove existing task types without proving they are obsolete.

---

## 13. Recommended Implementation Order

Complete the work in this order:

1. Audit the current implementation and identify reusable services, models, APIs, and UI.
2. Implement or extend company-scoped provider credential storage securely.
3. Implement or extend reusable provider connection management and Test Connection.
4. Implement the four model-assignment slots per company.
5. Implement the lightweight complexity classifier.
6. Integrate classification and company configuration into the existing routing engine.
7. Implement tier-aware fallback and bounded failure handling.
8. Integrate routing metadata with existing usage, credits, audit, and monitoring.
9. Add automated tests for security, tenant isolation, routing, fallback, and regressions.
10. Run tests and provide an implementation report.

Keep database migrations and API changes backward-compatible where practical. If a migration is needed, include it and explain how it should be applied.

Do not replace mock provider infrastructure with live calls just to make automated tests pass. Keep live provider verification separate and optional.

---

## Definition of Done

The task is complete only when:

- An authorized Product Owner/Admin can configure provider connections for each company.
- Provider credentials are stored securely and never exposed to the frontend after submission.
- A provider connection can be reused across multiple model assignments.
- Each company has Simple, Medium, Complex, and Fallback assignments.
- The classifier dynamically chooses a complexity tier for each request.
- The routing engine uses that company's assignment for the selected tier.
- Different companies can use different providers and models.
- Tenant isolation and plan permissions are enforced server-side.
- Fallback is attempted only for qualifying failures and only when eligible for the current tier.
- Fallback does not duplicate committed business side effects.
- Admins can test provider connectivity and identify incomplete/failed configuration.
- Usage, credits, and audit records identify the model actually used without exposing secrets.
- Automated tests cover the critical paths and existing functionality remains intact.
- The final report lists changed files, migrations, API/UI changes, tests run, results, and any remaining limitations.
