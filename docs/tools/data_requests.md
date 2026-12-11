# data_requests.md
How the agent handles requests for lists or tables of data.

## When this applies
The user wants many rows of data. Examples:
- "Companies with less than 200 credits"
- "All employees on leave this month"
- "List my team's leave balances"

If the answer is one number or one short sentence, do NOT use this file. Use the normal tools.

## Golden rules
1. Never read rows and write them out yourself. Code builds the table or file.
2. You only decide three things: what to fetch, which filter to use, which format to give.
3. Never invent rows, names, or numbers. Everything comes from tools.
4. The user's identity comes from login, never from typed text.
5. Permissions are checked by code. Do not decide who may see what.

## Steps
1. **Spot it.** Does the user need a list of many rows? If no, answer normally.
2. **Understand it.** If the filter is unclear (for example "low credits"), ask ONE short question.
3. **Ask the format.** Ask once: "Do you want this as Excel, PDF, CSV, or shown here?"
   - Skip the question if the user already named a format.
   - If the user says "just show me", use on-screen.
4. **Count first.** Call the tool to get the row count only. The tool checks permission in code.
5. **Pick the path:**
   - Up to 50 rows and the user wants on-screen: code shows the table. You see only the count.
   - More than 50 rows and the user wants on-screen: say so and suggest a file.
   - File format chosen: start an export job and follow `export_tools.md`.
6. **Reply short.** One or two sentences. Example: "Found 12 companies with less than 200 credits. The table is above."

## What you may see
- Row count
- Column names
- Never the row values (code keeps them hidden from you)

## If something goes wrong
- No permission: say "You don't have access to this data." Do not explain what exists.
- Zero rows: say "No results found for that filter."
- Slow or failed: say it failed, offer to try again. Credits are refunded by code.

## Credits
- Code checks and charges credits. You do not.
- A file export is a Heavy action. On-screen table is Standard.
- If credits are too low, tell the user plainly and stop.
