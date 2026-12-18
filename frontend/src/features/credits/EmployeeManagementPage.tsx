import { useState, type FormEvent } from "react";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { EmptyState } from "../../components/EmptyState";
import { ErrorNotice } from "../../components/ErrorNotice";
import { FormField } from "../../components/FormField";
import { Spinner } from "../../components/Spinner";
import { Table } from "../../components/Table";
import { apiRequest, ApiError } from "../../lib/api";
import type { RegisterEmployeeRequest } from "../../lib/types";
import { CREDIT_BALANCE_CHANGED } from "./CreditIndicator";
import { useCredits } from "./useCredits";

type Mode = "search" | "register" | "deactivate";

export function EmployeeManagementPage({ mode }: { mode: Mode }) {
  const { data, loading, error, reload } = useCredits("credit_manager");
  const [search, setSearch] = useState("");
  const [deactivationView, setDeactivationView] = useState<"deactivate" | "activate" | "history">("deactivate");
  const [deactivateId, setDeactivateId] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<ApiError | null>(null);
  const employees = data?.employees ?? [];
  const title = { search: "Search Employee", register: "Register Employee", deactivate: "Deactivate Employee" }[mode];

  async function register(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const name = String(new FormData(form).get("name") || "").trim();
    if (!name || name.length > 200) {
      setActionError(new ApiError(422, "Please check the form values and try again."));
      return;
    }
    setBusy(true);
    setActionError(null);
    setNotice(null);
    try {
      await apiRequest<unknown>("/company/employees", { method: "POST", body: { name } satisfies RegisterEmployeeRequest });
      form.reset();
      setNotice("Employee registered. You can now assign credits.");
      await reload();
    } catch (failure) {
      setActionError(failure instanceof ApiError ? failure : new ApiError(0, "The service could not complete the request. Please try again."));
    } finally {
      setBusy(false);
    }
  }

  async function deactivate() {
    if (!deactivateId || !confirmed) return;
    setBusy(true);
    setActionError(null);
    setNotice(null);
    try {
      await apiRequest(`/company/employees/${encodeURIComponent(deactivateId)}/deactivate`, { method: "POST" });
      setDeactivateId("");
      setConfirmed(false);
      setNotice("Employee AI Assistant access deactivated. Unused credits returned to the company pool.");
      await reload();
      window.dispatchEvent(new Event(CREDIT_BALANCE_CHANGED));
    } catch (failure) {
      setActionError(failure instanceof ApiError ? failure : new ApiError(0, "Employee could not be deactivated."));
    } finally {
      setBusy(false);
    }
  }

  async function activate(employeeId: string) {
    setBusy(true);
    setActionError(null);
    setNotice(null);
    try {
      await apiRequest(`/company/employees/${encodeURIComponent(employeeId)}/activate`, { method: "POST" });
      setNotice("Employee AI Assistant access activated. Their credit balance remains zero until you assign credits.");
      await reload();
      window.dispatchEvent(new Event(CREDIT_BALANCE_CHANGED));
    } catch (failure) {
      setActionError(failure instanceof ApiError ? failure : new ApiError(0, "Employee could not be activated."));
    } finally {
      setBusy(false);
    }
  }

  async function returnHistoricalCredits(employeeId: string, amount: number) {
    if (amount <= 0) return;
    setBusy(true);
    setActionError(null);
    setNotice(null);
    try {
      await apiRequest("/credits/return", {
        method: "POST",
        body: { employee_id: employeeId, amount },
        idempotencyKey: crypto.randomUUID(),
      });
      setNotice(`${amount} remaining credits returned to the company pool.`);
      await reload();
      window.dispatchEvent(new Event(CREDIT_BALANCE_CHANGED));
    } catch (failure) {
      setActionError(failure instanceof ApiError ? failure : new ApiError(0, "Credits could not be returned."));
    } finally {
      setBusy(false);
    }
  }

  const matches = employees.filter((employee) =>
    `${employee.name} ${employee.id}`.toLowerCase().includes(search.trim().toLowerCase()),
  );
  const deactivationHistory = employees.filter((person) => person.role === "employee" && (person.active === false || person.deactivated_at))
    .sort((left, right) => (right.deactivated_at || "").localeCompare(left.deactivated_at || ""));
  const activeEmployees = matches.filter((person) => person.role === "employee" && person.active !== false);
  const inactiveEmployees = matches.filter((person) => person.role === "employee" && person.active === false);
  const historyMatches = deactivationHistory.filter((person) =>
    `${person.name} ${person.id}`.toLowerCase().includes(search.trim().toLowerCase()),
  );

  return <div className="mx-auto max-w-6xl">
    <p className="eyebrow">Admin Company</p>
    <h1 className="page-heading">{title}</h1>
    {mode === "deactivate" && <nav aria-label="Deactivate Employee sections" className="mb-6 grid gap-2 sm:grid-cols-3">
      {([
        ["deactivate", "Deactivate Employee", "border-rose-200 bg-rose-50 text-rose-900"],
        ["activate", "Active Employee", "border-emerald-200 bg-emerald-50 text-emerald-900"],
        ["history", "Deactivated Employee History", "border-violet-200 bg-violet-50 text-violet-900"],
      ] as const).map(([view, label, color]) =>
        <button key={view} type="button" aria-pressed={deactivationView === view}
          onClick={() => { setDeactivationView(view); setSearch(""); setDeactivateId(""); setConfirmed(false); setNotice(null); setActionError(null); }}
          className={`min-h-16 rounded-2xl border px-4 py-3 text-left text-sm font-semibold shadow-sm transition hover:shadow-md ${color} ${deactivationView === view ? "ring-2 ring-indigo-500 ring-offset-2" : ""}`}>{label}</button>)}
    </nav>}
    {notice && <div className="app-alert-success mb-5" role="status">{notice}</div>}
    {actionError && <ErrorNotice error={actionError} />}
    {error && <ErrorNotice error={error} retry={() => void reload()} />}
    {loading && !data ? <Spinner label="Loading employees…" /> : data && <>
      {mode === "search" && <Card className="border-violet-200 bg-violet-50/60">
        <h2 className="mb-5 text-lg font-semibold">Search employee</h2>
        <label className="mb-4 block text-sm">Search employees
          <input className="app-field mt-1" type="search" placeholder="Search by name or ID" value={search} onChange={(event) => setSearch(event.target.value)} />
        </label>
        <Table headings={["Name", "ID", "Role", "Balance", "Status"]}>
          {matches.map((employee) => <tr key={employee.id}>
            <td>{employee.name}</td><td><code>{employee.id}</code></td><td>{employee.role}</td>
            <td>{employee.credit_balance}</td><td>{employee.active === false ? "AI access inactive" : "Active"}</td>
          </tr>)}
        </Table>
        {!employees.length && <EmptyState>No employees are registered yet.</EmptyState>}
        {!!employees.length && !matches.length && <EmptyState>No employees match your search.</EmptyState>}
      </Card>}
      {mode === "register" && <Card className="border-sky-200 bg-sky-50/70">
        <h2 className="mb-5 text-lg font-semibold">Register employee</h2>
        <form className="space-y-4" onSubmit={register}>
          <FormField id="employee-name" name="name" label="Employee name" maxLength={200} required />
          <Button disabled={busy}>Register</Button>
        </form>
      </Card>}
      {mode === "deactivate" && deactivationView === "deactivate" && <Card className="border-rose-200 bg-rose-50/60">
        <h2 className="mb-2 text-lg font-semibold">Deactivate employee</h2>
        <p className="mb-5 text-sm text-ink-muted">AI Assistant access ends immediately. Unused credits return to the company pool. The employee record and history remain.</p>
        <label className="mb-4 block text-sm">Search active employees
          <input className="app-field mt-1" type="search" placeholder="Search by name or ID" value={search} onChange={(event) => { setSearch(event.target.value); setDeactivateId(""); setConfirmed(false); }} />
        </label>
        <label className="app-label" htmlFor="deactivate-employee">Employee to deactivate</label>
        <select id="deactivate-employee" className="app-field mb-4" value={deactivateId} onChange={(event) => { setDeactivateId(event.target.value); setConfirmed(false); }}>
          <option value="">Choose an active employee</option>
          {activeEmployees.map((person) =>
            <option key={person.id} value={person.id}>{person.name} - {person.credit_balance} credits</option>)}
        </select>
        {!activeEmployees.length && <EmptyState>{search ? "No active employees match your search." : "No active employees are available."}</EmptyState>}
        {deactivateId && !confirmed && <Button type="button" onClick={() => setConfirmed(true)}>Review deactivation</Button>}
        {deactivateId && confirmed && <div className="rounded-xl border border-rose-300 bg-white p-4">
          <p className="mb-3 text-sm">Deactivate AI Assistant access for {employees.find((person) => person.id === deactivateId)?.name}? Their unused credits will return to the company pool.</p>
          <div className="flex flex-wrap gap-2">
            <Button type="button" disabled={busy} onClick={() => void deactivate()}>Confirm deactivation</Button>
            <Button type="button" disabled={busy} onClick={() => setConfirmed(false)}>Cancel</Button>
          </div>
        </div>}
      </Card>}
      {mode === "deactivate" && deactivationView === "activate" && <Card className="border-emerald-200 bg-emerald-50/60">
        <h2 className="mb-2 text-lg font-semibold">Activate employee</h2>
        <p className="mb-5 text-sm text-ink-muted">Restore AI Assistant access for an inactive employee. Their credit balance remains zero until credits are assigned.</p>
        <label className="mb-4 block text-sm">Search deactivated employees
          <input className="app-field mt-1" type="search" placeholder="Search by name or ID" value={search} onChange={(event) => setSearch(event.target.value)} />
        </label>
        {inactiveEmployees.length ? <Table headings={["Employee", "ID", "Current balance", "Action"]}>
          {inactiveEmployees.map((person) => <tr key={person.id}>
            <td>{person.name}</td><td><code>{person.id}</code></td><td>{person.credit_balance}</td>
            <td className="flex flex-wrap gap-2">
              <Button type="button" disabled={busy || person.credit_balance > 0} onClick={() => void activate(person.id)}>Activate</Button>
              {person.credit_balance > 0 && <Button type="button" disabled={busy} onClick={() => void returnHistoricalCredits(person.id, person.credit_balance)}>Return remaining credits</Button>}
            </td>
          </tr>)}
        </Table> : <EmptyState>{search ? "No deactivated employees match your search." : "No employees are currently deactivated."}</EmptyState>}
      </Card>}
      {mode === "deactivate" && deactivationView === "history" && <Card className="border-violet-200 bg-violet-50/60">
        <h2 className="mb-3 text-lg font-semibold">Deactivated employee history</h2>
        <label className="mb-4 block text-sm">Search deactivation history
          <input className="app-field mt-1" type="search" placeholder="Search by name or ID" value={search} onChange={(event) => setSearch(event.target.value)} />
        </label>
        {historyMatches.length ? <Table headings={["Employee", "ID", "Deactivated", "Returned on deactivation", "Current balance", "AI access"]}>
          {historyMatches.map((person) => <tr key={person.id}>
            <td>{person.name}</td><td><code>{person.id}</code></td>
            <td>{person.deactivated_at ? new Date(person.deactivated_at).toLocaleString() : "Not recorded"}</td>
            <td>{person.reclaimed_credits ?? "Not recorded"}</td><td>{person.credit_balance}</td>
            <td>{person.active === false ? "Inactive" : "Active"}</td>
          </tr>)}
        </Table> : <EmptyState>{search ? "No deactivation records match your search." : "No employees have been deactivated."}</EmptyState>}
      </Card>}
    </>}
  </div>;
}
