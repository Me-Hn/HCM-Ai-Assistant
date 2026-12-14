# model_routing.md

## What this file does
Decides which AI model answers each request. Goal: keep cost low.
Simple and company-policy questions go to the cheap model. The expensive model is the exception.

## Who decides
Code decides, not the AI. A small router function picks the model before the AI runs.
The AI can never choose or change its own model.

## Two levels
| Level | Models (examples) | Used for |
|---|---|---|
| Light (default) | Llama, Qwen | Everything normal |
| Strong (exception) | Gemini or similar | Only the cases listed below |

Model names are NOT written in code. They live in a settings table
(level -> provider -> model name), so they can change without a release.
Each company can override the global Light model with an existing Light model
row. An unset override follows the global Light model. Strong model selection
and Strong access switches retain their existing behavior.

## Rules
1. Company policy questions always use Light.
2. Simple data questions (leave balance, profile, status) use Light.
3. Short answers, rewriting a tool result into a sentence: Light.
4. Strong is allowed only when:
   - the task is a long document summary or comparison, or
   - the task is a multi-step workflow that needs hard reasoning, or
   - Light failed twice on a non-policy task, and the company allows automatic fallback.
5. Policy questions never use Strong, even after Light fails. They return an error instead.
6. If unsure, use Light.
7. Never send a request to Strong if the company has Strong turned off, or if the request has personal data and the company has not allowed that.
8. Never use the model to look up HR numbers or names. They come from tools only.

## Fallback
- If Light fails (error or timeout): retry Light once.
- Only then move to Strong, and only if rule 4 and rule 6 allow it.
- Always record that a fallback happened and why.

## Every request must write
The routing reason, the level chosen, and the exact model name used.
See `usage_tracking.md`.
