# export_tools.md
How the agent uses the export tools for any list of data.

## Tools used
- `create_export_job`: starts building a file or table.
- `get_export_status`: checks if the job is done.

## create_export_job: what you send
- `dataset`: what list to fetch (see allowed list below)
- `filters`: simple conditions, like `credits < 200`
- `format`: `table`, `csv`, `excel`, or `pdf`

You never send a user ID or company ID. Code adds them from login.

## Allowed datasets (MVP)
| dataset | Who can ask (checked by code) |
|---|---|
| company_credits | Product Owner only (all companies) |
| employee_credits | Credit Manager (own company only) |
| leave_balances | Employee (self), Manager (own team), HR (own company) |
| follow_up_leads | Same as before |

If the user asks for a dataset not on this list, say you can't export it yet.

## Which format to suggest
- **table (on screen):** small lists, quick look.
- **csv:** big lists, data to open in other tools.
- **excel:** lists the user will sort, filter, or edit.
- **pdf:** lists to read, print, or share.

Do not push a format. Ask, then follow the answer.

## After starting a job
1. Tell the user it is started: "Your Excel file is being prepared."
2. Call `get_export_status`. Do not call it more than once every few seconds.
3. When done, give the download link from the tool. Do not make up links.
4. If it fails, say so once and offer to retry.

## Limits
- On-screen table: 50 rows maximum.
- Files: row limit set by settings (not by you).
- Download links expire. Code sets the time. If expired, offer to create it again.

## Never do
- Never copy rows into your reply.
- Never summarise values you did not get from a tool.
- Never export data to a place outside the app.
