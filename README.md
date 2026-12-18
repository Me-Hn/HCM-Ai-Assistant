# HCM AI Assistant

An AI assistant inside an HCM system that answers policy questions, looks up HR data, exports leads, runs approval workflows, and keeps audit records.

## Docker development setup

Prerequisite: Docker Compose. Create `.env` from `.env.example` once and add any
required secrets; Docker Compose reads that file without copying it into the image.

Run the full development stack from the project root:

```bash
docker compose up -d --wait
```

This starts PostgreSQL, the mock backend on port `9000`, the agent on port `8000`,
and the dashboard on port `8080`. The agent applies pending migrations before it
starts. The Python services mount the project directory and use Uvicorn reload, so
code changes take effect automatically.

Open `http://127.0.0.1:8080/login` and use one of the mock development tokens:
`employee`, `credit-manager`, or `product-owner`.
When signing in as **Admin Company** (development token `credit-manager`), choose a registered company from the
company list. Use **Switch company** in the dashboard header to sign in to
another one. The mock backend also accepts `credit-manager:<company-id>` for
direct API testing; the company ID must exist in `mock_data/companies.json`.
After signing in as Admin Company for a company, open **Company credits** to
register employees, then assign them credits from that company's pool. Each
new employee starts with zero credits and appears in the selector immediately.
For local development, an employee can sign in with the fake token
`employee` and choose their registered employee on the login page. The direct
fake token `employee:<employee-id>` also works for API testing. This
mock token is for development only; production authentication and the real HCM
connector are not implemented.

Open **Insights** in any role for current credit balances, all-time net usage,
and low-credit alerts. Admin Company can search employees in Insights and
Company credits. Product Owner can search companies in Insights and Companies,
then choose a company to inspect its employees. The server scopes these views
to the signed-in role.

Open **Chat** to ask a question about an active policy in your company. The
assistant returns matching policy text with its name, version, and page. A
search uses the configured Standard credit price and is recorded in the audit
log. The conversation stays on the open page; reloading starts a new one.
The chat also answers "Who am I?" and similar identity questions from the
verified `/me` response without spending credits. The mock backend includes a
display name for users present in its employee data; if the identity service does not provide
one, the assistant reports only the verified user ID, role, and company ID.

## Credit pricing and charging

The existing company pool, employee balances, and append-only ledger remain in
`mock_data/`. Product prices are configured in `mock_data/price_list.json`:
Simple = 1, Standard = 2, Complex = 5 credits. `Heavy` remains a legacy alias
at 5 credits for existing callers. To change a price, edit that file; the
intent-to-complexity mapping is separate in `app/credits/pricing.py`. To add an
operation, map its intent and module there, then register and authorize its
executor in `app/tools/runner.py`. An unregistered operation is never charged.
Export prices and row limits are stored separately in the PostgreSQL
`export_settings` table.

The server classifies chat questions before choosing policy search. Clear
policy questions use the Standard price; unrelated, ambiguous, and currently
unsupported HCM operations return a safe response without running a tool or
spending credits. The runner checks permissions and validated inputs, debits
an employee's own balance or an Admin Company's company pool under the mock
connector lock before billable work, and refunds the same credit source if the
tool or answer generation fails. A completed call keeps the debit. The ledger
records the funding source on `charged` and `refunded` entries;
audit records capture the intent, module, complexity, and final usage status.
The company pool is reduced when credits are assigned to an employee or when a
Admin Company uses a billable tool. Employee spending does not reduce that
pool a second time. Reusing a request
ID in the internal charge function is idempotent. The chat API generates a new
ID for each HTTP request, so a successful client retry is a new charge.
For company allocations and employee assignments, callers can supply a UUID
`Idempotency-Key` header. Repeating the same operation with that key returns the
original ledger entry; reusing it with different details is rejected. Without
that header, each API request is a new allocation or assignment.

There is currently no product-wide credit pool or allocation cap. The product
owner can allocate credits to a company without a global balance check. A
product-level source of available credits and its configured limit are an
unresolved requirement; add and enforce that source before promising a capped
allocation. Do not infer a cap from the sum of company pools or from demo data.

## Tables and exports

The chat supports list requests for `company_credits`, `employee_credits`,
`leave_balances`, and `follow_up_leads`. It asks for a format when one is missing.
Code checks the dataset permission and counts rows before building a table or
file. The agent receives only the count, column names, job status, and link.
Rows stay in the mock backend and the export builder. Tables show at most 50
rows; larger results need CSV, Excel, or PDF. File limits and prices come from
`export_settings`. A completed export is charged once. Failed builds do not
charge; a failure after debit triggers a refund and an export audit event.

The authenticated API exposes `POST /exports/count`, `POST /exports/jobs`,
`GET /exports/jobs/{job_id}`, and `GET /exports/jobs/{job_id}/content`.
The dashboard proxies status and downloads through its signed session. Links
expire after 15 minutes. Jobs and file bytes are held in this process's memory,
so a restart ends pending jobs and invalidates links. The mock backend provides
fake JSON rows and test cases for no permission, zero rows, and slow responses.
For the MVP, follow-up leads are visible to Admin Company users in their company
and product owners across companies. Manager and HR leave exports require a
matching credit account in the mock credit data before they can be charged.

Policy answer generation uses the active Light model in PostgreSQL
`model_settings`. For Groq, set `GROQ_API_KEY` in `.env`; the app uses
`https://api.groq.com/openai/v1` and stages `openai/gpt-oss-20b` as Light.
The startup migration activates this model when no Light model is active or
when the active model is the initial `qwen3` seed. When the Groq seed migration
first applies, it also switches an active Qwen Light model to Groq. Later owner
selections are preserved. The product owner's **Model settings** page can select another
Groq model ID if needed. Restart the agent after changing the key. For Docker,
run `docker compose up -d --force-recreate agent`.

The earlier Qwen configuration remains available for existing deployments.
The initial staged setting is provider `qwen`, model name `qwen3`.
Set `QWEN3_BASE_URL` in `.env` to the OpenAI-compatible API root (usually ending
in `/v1`); the agent appends `/chat/completions`. The URL must be reachable by
the agent process. If the endpoint requires a bearer token, set `LLM_API_KEY`.
The model name must match the identifier exposed by your host; change it in
the product owner's **Model settings** page if needed. The startup migration
command activates Qwen only when `QWEN3_BASE_URL` is set and no Groq key is set. After editing `.env`
for Docker, recreate the agent container with `docker compose up -d --force-recreate agent`
so it receives the new value and runs that command. Until then, installations
with no active Light model continue using the earlier Gemini answer path.
Gemini remains the embedding and optional reranking provider for policy search.
Reranking calls are recorded separately as `policy_rerank`; embedding calls are
outside chat token reporting.

The product owner can choose a Light model separately for each company on
**Model settings**. Company A can use Groq while Company B uses Gemini; a company
with no override follows the global Light model. Groq and Gemini require their
server API keys; OpenAI-compatible models require a configured base URL. The choice applies
to new provider calls; cached answers continue to use their existing result until
the cache expires or the model selection changes.

The product owner's **Model usage** page in both dashboards shows routed chat
and Gemini reranking calls, with company and model totals, provider input and
output token counts, estimated cost, failures, and fallbacks. Cost is left unknown
until both token counts and input/output prices are available. The owner can
set prices and the active model for each level in **Model settings**. Strong,
automatic fallback, and personal-data use of Strong start disabled for every
company. Policy questions never route to Strong. Provider usage is stored
separately from customer credit charges. Cached answers do not make a provider
call or create a usage row. The mock connector
serializes local writes with a file lock, but its JSON balance files and JSONL
ledger are not one durable transaction across crashes. The mock records also
have no company or employee active-status field; production use needs a real
transactional connector and active-status checks.

Follow all service logs:

```bash
docker compose logs -f
```

Follow one service:

```bash
docker compose logs -f agent
```

Run the test suite inside the agent container:

```bash
docker compose exec agent python -m pytest -q
```

Stop the stack while keeping the database volume:

```bash
docker compose down
```

Reset the complete stack, including all database data:

```bash
docker compose down -v
```

## Local Python development

### Windows without Docker

From PowerShell in the project folder, start the mock backend, API, dashboard,
and project-local PostgreSQL database with:

```powershell
.\.venv-win\Scripts\python.exe -m scripts.run_windows
```

Open `http://127.0.0.1:8080/login` and sign in with `employee`, `credit-manager`,
or `product-owner`. Keep the startup terminal open. Press Ctrl+C to stop the
stack. The database persists under `.hcm-local/data` and listens on port `55432`.
The PostgreSQL log is at `.hcm-local/postgresql.log`.
For tests run directly on Windows, set `DATABASE_URL` in `.env` to use
`127.0.0.1:55432` instead of the Docker port `5432`, then run
`.\.venv-win\Scripts\python.exe -m pytest -q` while the local database is
running. Tests create and migrate a separate `hcm_ai_test` database, leaving
the dashboard's policies alone. The suite also selects the Windows event loop
required by psycopg.

For a new Windows x64 checkout, set up the local dependencies first. These steps
require Python 3.12, internet access, and the Windows `curl.exe` command:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
python -m venv .venv-win
.\.venv-win\Scripts\python.exe -m pip install -r requirements.txt
New-Item -ItemType Directory -Force .hcm-local | Out-Null
curl.exe --fail --location --output .hcm-local/micromamba.exe https://github.com/mamba-org/micromamba-releases/releases/latest/download/micromamba-win-64
$runtime = (Resolve-Path .hcm-local).Path
.\.hcm-local\micromamba.exe --no-rc --root-prefix "$runtime/mamba" create --yes --prefix "$runtime/postgresql" --override-channels --channel https://conda.anaconda.org/conda-forge "postgresql=16" "pgvector=0.8.6"
```

If you created `.env` from the example, generate a local session secret with
`python -c "import secrets; print(secrets.token_urlsafe(32))"` and set
`DASHBOARD_SESSION_SECRET` in `.env` to that value before starting the stack.

### Linux and macOS

The existing `.env` values continue to use localhost for running services outside
Docker. Prerequisites: Python 3.11 or newer and PostgreSQL.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Start the database and apply migrations before running the apps or tests. Set
`PROVIDER_CREDENTIALS_KEY` to a stable Fernet key before adding company provider
connections; generate one with the command in `.env.example` and store it outside
source control. The Product Owner can then save and test a company connection and
assign its models from **Model settings**. Existing global Light/Strong settings
remain available for companies without a company routing configuration.

```bash
docker compose up -d --wait db
python -m scripts.migrate
python -m pytest -q
```

Run one harmless live Gemini embedding check after setting `GEMINI_API_KEY` in
`.env`:

```bash
python -m scripts.check_gemini
```

Policy uploads are embedded by numbered section where possible. If chunking
changes after a policy was uploaded, rebuild that active policy's search chunks
from its stored original file without creating a new version:

```bash
python -m scripts.reindex_policy <policy-uuid>
```

The command requires `DATABASE_URL` and `GEMINI_API_KEY` in `.env`. It replaces
the selected policy's chunks in one database transaction.

## Structure

- `agent_instructions/` - AI agent configuration files
- `app/` - Python FastAPI application
- `mock_data/` - Mock JSON data for testing
- `dashboard/` - Python/Jinja2/HTMX administration dashboard

See Agent.md for detailed documentation.
