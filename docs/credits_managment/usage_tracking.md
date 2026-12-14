# usage_tracking.md

## What this file does
Defines what is recorded for every AI call, so the product owner can see
which model was used, for what, and how many tokens it cost.

## Who sees what
- Product owner: all companies, all models, all tokens.
- Company admin: only their own company (optional, later).
- Normal employees: nothing.
Access is checked in code, not in AI instructions.

## One record per AI call (written by code, cannot be edited)
- request_id, time
- company_id, user_id
- task_type (policy_question, leave_balance, summary, workflow, ...)
- level (Light or Strong)
- provider (for example: meta, alibaba, google)
- model_name: the exact name the provider sends back in its response
- routing_reason (for example: "policy question -> Light")
- input_tokens, output_tokens, total_tokens: taken from the provider response, never guessed
- cost_estimate: tokens x price from the settings table
- response_time
- success or failed
- fallback_used (yes/no) and fallback_reason

## Dynamic model names
Do not hard-code names like "gemini". Save and show whatever name the
provider returns (for example a new version number). If a new model is
added in settings, it shows up on the dashboard with no code change.

## What is NOT stored
No question text, no answer text, no HR data in this record.
Only ids, counts, names of models, and reasons.

## Owner dashboard (what it shows)
- Table of requests with the fields above
- Filters: company, provider, model, level, task type, date
- Totals: input, output, and total tokens per company and model, plus daily groups
- Share of requests on Light vs Strong
- Alert list: Strong used for a task that should be Light
- Failed calls and fallbacks

The React dashboard shows the company and model totals and paginated call details
at `/owner/usage`. The server-rendered dashboard exposes the same breakdown.
Cached answers and rerank results do not generate provider calls or usage rows.
Gemini policy reranking is a separate `policy_rerank` call when enabled; its
cost stays unknown until a price source for that task is configured.

## Rules for the agent
- Do not skip writing this record, even when the call fails.
- Write it automatically in code after each call.
- Do not show model names or token counts to normal users.
