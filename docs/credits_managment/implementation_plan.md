# implementation_plan.md
 
How to build `model_routing.md` and `usage_tracking.md`.
Language: Python. Backend: FastAPI. Database: Postgres.
Build one step at a time. Do not start the next step until the tests of the current step pass.
 
## Safe defaults (until the open questions are answered)
- Strong model is OFF for every company (`strong_allowed = false`).
- No automatic move from Light to Strong (`auto_fallback = false`).
- Strong is never used for requests with personal HR data (`strong_for_personal_data = false`).
These are settings, so they can be changed later without new code.
 
## Folder layout
```
app/
  routing/
    router.py        # picks the model (step 2)
    llm_client.py    # calls the model and writes the record (step 3)
  usage/
    schema.sql       # tables (step 1)
    recorder.py      # saves usage records (step 3)
  api/
    owner_usage.py   # owner dashboard endpoints (step 4)
tests/
  test_router.py
  test_recorder.py
  test_owner_usage.py
```
 
## Step 1: Tables (`schema.sql`)
 
**model_settings**: which model is used for each level
- id, level ("light" or "strong"), provider, model_name
- input_price_per_1k, output_price_per_1k
- active (true/false), updated_at
 
**company_settings**: per company switches
- company_id
- strong_allowed (default false)
- auto_fallback (default false)
- strong_for_personal_data (default false)
 
**usage_records**: one row per AI call
- id, request_id, created_at, company_id, user_id
- task_type, level, provider, model_name
- routing_reason
- input_tokens, output_tokens, total_tokens
- cost_estimate, response_ms
- success, fallback_used, fallback_reason
 
Rules:
- `usage_records` is append-only. Block UPDATE and DELETE in the database (permission or trigger).
- No question text, no answer text, no HR data in any column.
- Add indexes on (company_id, created_at) and (model_name, created_at).
 
Done when: tables are created and a test proves an UPDATE on `usage_records` fails.
 
## Step 2: Router (`router.py`)
 
One plain function. No network calls. No AI inside it.
 
```python
choose_model(
    task_type,            # see list below
    company_id,
    light_failures,       # how many times Light failed for this request
    has_personal_data,    # true/false
) -> RouteDecision(level, provider, model_name, reason)
```
 
Task types: `policy_question`, `leave_balance`, `profile_lookup`,
`short_rewrite`, `long_summary`, `workflow_reasoning`.
 
Logic, in this order. The first rule that matches wins.
1. `policy_question` -> always Light. Never Strong, not even after failures.
   If Light fails twice, return an error result.
2. `leave_balance`, `profile_lookup`, `short_rewrite` -> Light.
   After two Light failures, Strong is allowed only if `can_use_strong` (below) is true and `auto_fallback` is true. Otherwise return an error result.
3. `long_summary`, `workflow_reasoning` -> Strong if `can_use_strong` is true. Otherwise Light, with a reason that says why.
4. Anything unknown -> Light.
 
`can_use_strong` is true only when all of these are true:
- the company has `strong_allowed`
- `has_personal_data` is false, or the company has `strong_for_personal_data`
 
Priority in one line: the policy rule beats fallback; the company switches beat everything else.
 
The model name is read from `model_settings` (active row for that level). Never written in code.
Every decision returns a `reason` text, for example `"policy question -> Light"`.
 
Done when these tests pass (`test_router.py`):
- Policy question always returns Light, for every company setting.
- Strong never returned when `strong_allowed` is false.
- Strong never returned when `has_personal_data` is true and the personal-data switch is off.
- Unknown task type returns Light.
- Two Light failures with `auto_fallback` false does not return Strong.
- Policy question after two Light failures returns an error, never Strong, even when every company switch is on.
- `leave_balance` after two Light failures returns Strong only when `strong_allowed`, `strong_for_personal_data`, and `auto_fallback` are all true.
- Changing `model_name` in settings changes the result with no code change.
 
## Step 3: Call the model and write the record (`llm_client.py`, `recorder.py`)
 
```python
call_with_routing(request_id, company_id, user_id, task_type, messages, has_personal_data)
```
 
What it does:
1. Calls `choose_model`.
2. Calls the chosen model.
3. Reads from the provider's reply: the exact model name, input tokens, output tokens. Never estimate.
4. Works out `cost_estimate` from the price in `model_settings`.
5. Calls `record_usage(...)`. This runs in a `finally` block, so a record is written even when the call fails.
6. If Light failed: retry Light once. After that, follow the router (rule 3).
 
Done when these tests pass (`test_recorder.py`), using a fake model client:
- A record is written for a success.
- A record is written for a failure.
- `model_name` in the record is the name from the reply, not from settings.
- Token numbers match the reply exactly.
- `fallback_used` and `fallback_reason` are set when a fallback happens.
- The record contains no message text.
 
### Model API format (for `llm_client.py`)
- Use one small interface so the rest of the code never sees provider details:
  `chat(messages, model_name) -> (text, model_name_from_reply, input_tokens, output_tokens)`
- Write one adapter per provider. Start with an adapter for the OpenAI-style chat format. Most hosts for Llama and Qwen3 (for example vLLM or Ollama) accept it.
- Add a Gemini adapter only when Strong is turned on.
- If a provider does not return token counts, the adapter must say so and the record saves the tokens as empty (null). Do not estimate.
 
### Out of scope for this plan
- Embeddings and reranking (policy search). Qwen3 chat models do not do these; they use separate models. Plan them in the policy knowledge step. When added, each call also writes a usage record with `task_type = "embedding"`.
 
## Step 4: Owner endpoints (`owner_usage.py`)
 
All endpoints check the Product Owner role in code. Any other role gets 403.
 
- `GET /owner/usage`: list of records. Filters: company, model, level, task_type, date range. Paged.
- `GET /owner/usage/summary`: totals of tokens and cost per model, per company, per day. Share of Light vs Strong.
- `GET /owner/usage/alerts`: Strong used for a task type that should be Light; failed calls; fallbacks.
 
Done when these tests pass (`test_owner_usage.py`):
- Company admin and employee get 403.
- Filters return only matching rows.
- Totals equal the sum of the rows.
- A new model name in the records shows up with no code change.
 
## Step 5: Owner dashboard page
- Table of records with the filters from step 4.
- Cards: total tokens, total cost, Light vs Strong share.
- Alerts list.
- Model names shown exactly as saved in the record.
 
## Step 6: Settings page for the owner
- Edit `model_settings` (level, provider, model name, prices).
- Switch `strong_allowed` and `auto_fallback` per company.
- Every change writes an audit record.
 
## Rules for whoever builds this
- Permissions are checked in code, never only in AI instructions.
- The AI never picks its own model.
- Do not invent HR data. Numbers and names come from tools.
- Do not store prompt or answer text in usage records.
- Do not add new libraries or tables that are not listed here without asking.
 