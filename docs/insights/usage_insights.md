# Usage Insights

Two views of the same data. Reference design: the Usage dashboard mockup.

## Who sees what

| | Admin (product owner) | Credit Manager (company) |
|---|---|---|
| Companies | All companies | Own company only |
| Credits | Credits given to each company, used, left | Credits left for the company and for each employee |
| Tokens, providers, models | Yes | No (this is your cost, not theirs) |
| Failed calls and reasons | All | Own company, in plain words |
| Fallback count, data check | Yes | No |
| Alerts | Spikes, low credits, failures | Low credits, spikes in own company |

Rule: this is enforced in code. The company ID comes from login, never from the request or the AI. A Credit Manager can never read another company's rows.

## Admin view (top to bottom)

1. Filters: date range, company, provider, "Failed only".
2. Data check notice (calls missing token counts) with "View these calls".
3. Summary cards: total calls, total tokens, failed calls, credits used, each with change vs last period.
4. Usage over time (calls per day).
5. Top 5 companies.
6. Why calls failed, provider share, fallbacks and alerts.
7. Details table, grouped by company with expand arrows. Failed rows get a red tag.

## Credit Manager view (top to bottom)

1. **Credits left card.** Big number, plus "given / used / left" for the period.
2. **Low-credit warning banner** (see below), shown above everything.
3. Credits used over time (per day).
4. Employees table: name, credits assigned, used, left. Sort by "least left". A "Give credits" button for each row.
5. Failed actions and refunds (so they see credits came back).

## Low-credit warning

Two levels. Check the company balance and each employee balance.

| Level | When (suggested, change in settings) | Banner |
|---|---|---|
| Warning (yellow) | Left is 20% or less of credits given | "Credits are running low. [N] left." |
| Critical (red) | Left is 5% or less, or enough for fewer than [X] actions | "Credits almost finished. Assistant will stop at 0." |
| Empty | 0 left | "No credits left. Ask your product owner for more." |

- Thresholds live in the settings table, not in code.
- Show the banner on every page of the dashboard for the Credit Manager, not only on Usage.
- Also send a notification once per level (not on every check). Reset when credits are added.
- Admin sees the same companies in an "Alerts" box, so they can top up.
- Never show only with colour. Add words and an icon.

## Data sources

- Credits and spending: the credit record (uneditable). Never add up from chat history.
- Calls, tokens, failures: the audit record.
- Numbers come from the database. The AI never writes or guesses them.
- Cache: do not cache credit balances (decision in project_context.md).

## Still to decide

- Do credits expire? If yes, add "expires on" to the card and a warning.
- Can the Credit Manager take credits back from an employee?
- Is the low-credit level the same for all companies, or can each company set its own?
