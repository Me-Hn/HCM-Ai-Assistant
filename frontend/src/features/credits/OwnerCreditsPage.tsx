import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Building2, History, Users } from "lucide-react";
import { apiRequest, ApiError } from "../../lib/api";
import type { CompanyPool, CreditLedgerEntry } from "../../lib/types";
import { Card } from "../../components/Card";
import { ErrorNotice } from "../../components/ErrorNotice";
import { Spinner } from "../../components/Spinner";
import { Table } from "../../components/Table";
import { EmptyState } from "../../components/EmptyState";
import { Button } from "../../components/Button";
import { positiveWholeNumber } from "../../lib/validation";

type EmployeeCredit = {
  id: string;
  name: string;
  credits_given: number;
  credits_used: number;
  credits_left: number;
  companyName?: string;
};
type CompanyOverview = { role: "product_owner"; employees: EmployeeCredit[] };
type DateFilters = { user_id: string; date_from: string; date_to: string };
const companyColors = [
  "border-sky-200 bg-sky-50 text-sky-900",
  "border-violet-200 bg-violet-50 text-violet-900",
  "border-emerald-200 bg-emerald-50 text-emerald-900",
  "border-amber-200 bg-amber-50 text-amber-900",
  "border-rose-200 bg-rose-50 text-rose-900",
];

export function OwnerCreditsPage() {
  const [section, setSection] = useState<"employees" | "remove" | "deactivate" | "activate" | "history">("employees");
  const [companies, setCompanies] = useState<CompanyPool[] | null>(null);
  const [companiesError, setCompaniesError] = useState<ApiError | null>(null);
  const [companySearch, setCompanySearch] = useState("");
  const [selectedCompanyId, setSelectedCompanyId] = useState<string | null>(null);
  const [filters, setFilters] = useState<DateFilters>({ user_id: "", date_from: "", date_to: "" });
  const [entries, setEntries] = useState<CreditLedgerEntry[] | null>(null);
  const [historyError, setHistoryError] = useState<ApiError | null>(null);
  const [employees, setEmployees] = useState<EmployeeCredit[] | null>(null);
  const [employeesError, setEmployeesError] = useState<ApiError | null>(null);
  const [refreshVersion, setRefreshVersion] = useState(0);
  const [deactivateId, setDeactivateId] = useState("");
  const [activateId, setActivateId] = useState("");
  const [confirmDeactivation, setConfirmDeactivation] = useState(false);
  const [confirmCleanupId, setConfirmCleanupId] = useState("");
  const [deactivationBusy, setDeactivationBusy] = useState(false);
  const [deactivationNotice, setDeactivationNotice] = useState<string | null>(null);
  const [deactivationError, setDeactivationError] = useState<ApiError | null>(null);
  const [removeCompanyId, setRemoveCompanyId] = useState("");
  const [removalBusy, setRemovalBusy] = useState(false);
  const [removalNotice, setRemovalNotice] = useState<string | null>(null);
  const [removalError, setRemovalError] = useState<ApiError | null>(null);
  const pendingRemoval = useRef<{ companyId: string; amount: number; key: string } | null>(null);

  useEffect(() => {
    let active = true;
    void apiRequest<CompanyPool[]>("/admin/companies")
      .then((rows) => { if (active) setCompanies(rows); })
      .catch((failure) => { if (active) setCompaniesError(failure instanceof ApiError ? failure : new ApiError(0, "Companies could not be loaded.")); });
    return () => { active = false; };
  }, [refreshVersion]);

  const selectedCompany = companies?.find((company) => company.id === selectedCompanyId);
  const query = useMemo(() => {
    const params = new URLSearchParams();
    if (selectedCompanyId) params.set("company_id", selectedCompanyId);
    for (const key of ["user_id", "date_from", "date_to"] as const) {
      if (filters[key]) params.set(key, filters[key]);
    }
    return params.size ? `?${params}` : "";
  }, [selectedCompanyId, filters]);

  useEffect(() => {
    let active = true;
    setEntries(null);
    setHistoryError(null);
    void apiRequest<CreditLedgerEntry[]>(`/credits/ledger${query}`)
      .then((rows) => { if (active) setEntries(rows); })
      .catch((failure) => { if (active) setHistoryError(failure instanceof ApiError ? failure : new ApiError(0, "Credit history could not be loaded.")); });
    return () => { active = false; };
  }, [query, refreshVersion]);

  useEffect(() => {
    let active = true;
    setEmployees(null);
    setEmployeesError(null);
    if (section !== "employees") return () => { active = false; };
    if (selectedCompanyId) {
      void apiRequest<CompanyOverview>(`/usage/overview?company_id=${encodeURIComponent(selectedCompanyId)}`)
        .then((overview) => { if (active) setEmployees(overview.employees); })
        .catch((failure) => { if (active) setEmployeesError(failure instanceof ApiError ? failure : new ApiError(0, "Employee credits could not be loaded.")); });
    } else if (companies) {
      void Promise.all(companies.map(async (company) => {
        const overview = await apiRequest<CompanyOverview>(`/usage/overview?company_id=${encodeURIComponent(company.id)}`);
        return overview.employees.map((employee) => ({ ...employee, companyName: company.name }));
      }))
        .then((groups) => { if (active) setEmployees(groups.flat()); })
        .catch((failure) => { if (active) setEmployeesError(failure instanceof ApiError ? failure : new ApiError(0, "Employee credits could not be loaded.")); });
    }
    return () => { active = false; };
  }, [selectedCompanyId, companies, section, refreshVersion]);

  async function deactivateCompany(companyId: string) {
    if (!companyId || (companyId !== deactivateId && companyId !== confirmCleanupId)) return;
    setDeactivationBusy(true);
    setDeactivationError(null);
    setDeactivationNotice(null);
    try {
      const result = await apiRequest<CompanyPool>(`/admin/companies/${encodeURIComponent(companyId)}/deactivate`, { method: "POST" });
      setDeactivateId("");
      setConfirmDeactivation(false);
      setConfirmCleanupId("");
      setDeactivationNotice(`${result.name} AI Assistant access deactivated. ${result.returned_credits ?? 0} unused credits returned; current balance is zero.`);
      setRefreshVersion((current) => current + 1);
    } catch (failure) {
      setDeactivationError(failure instanceof ApiError ? failure : new ApiError(0, "Company could not be deactivated."));
    } finally {
      setDeactivationBusy(false);
    }
  }

  async function activateCompany(companyId: string) {
    setDeactivationBusy(true);
    setDeactivationError(null);
    setDeactivationNotice(null);
    try {
      const result = await apiRequest<CompanyPool>(`/admin/companies/${encodeURIComponent(companyId)}/activate`, { method: "POST" });
      setActivateId("");
      setDeactivationNotice(`${result.name} AI Assistant access activated. Its credit balance remains zero; assign new credits when needed.`);
      setRefreshVersion((current) => current + 1);
    } catch (failure) {
      setDeactivationError(failure instanceof ApiError ? failure : new ApiError(0, "Company could not be activated."));
    } finally {
      setDeactivationBusy(false);
    }
  }

  function applyFilters(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    setFilters({
      user_id: String(fields.get("user_id") || "").trim(),
      date_from: String(fields.get("date_from") || ""),
      date_to: String(fields.get("date_to") || ""),
    });
  }

  async function removeCredits(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const amount = positiveWholeNumber(String(new FormData(form).get("amount") || ""));
    const company = companies?.find((item) => item.id === removeCompanyId);
    if (!company || amount === null || amount > company.credit_pool || company.active === false) {
      setRemovalError(new ApiError(422, "Choose an active company and an amount within its available pool."));
      return;
    }
    const prior = pendingRemoval.current;
    const key = prior?.companyId === company.id && prior.amount === amount ? prior.key : crypto.randomUUID();
    pendingRemoval.current = { companyId: company.id, amount, key };
    setRemovalBusy(true);
    setRemovalError(null);
    setRemovalNotice(null);
    try {
      await apiRequest(`/admin/companies/${encodeURIComponent(company.id)}/credits/return`, {
        method: "POST", body: { amount }, idempotencyKey: key,
      });
      pendingRemoval.current = null;
      form.reset();
      setRemoveCompanyId("");
      setRemovalNotice(`${amount} unused credits returned from ${company.name}.`);
      setRefreshVersion((current) => current + 1);
    } catch (failure) {
      if (failure instanceof ApiError && failure.status >= 400 && failure.status < 500) pendingRemoval.current = null;
      setRemovalError(failure instanceof ApiError ? failure : new ApiError(0, "Credits could not be returned."));
    } finally {
      setRemovalBusy(false);
    }
  }

  return (
    <div className="mx-auto max-w-6xl">
      <p className="eyebrow">Credits</p>
      <h1 className="page-heading">Credit history</h1>
      <p className="mb-5 text-ink-muted">Review company credit activity and employee balances.</p>

      <nav aria-label="Credit History sections" className="mb-6 grid gap-2 sm:grid-cols-2 lg:grid-cols-5">
        {([
          ["employees", "Employee credits", "border-sky-200 bg-sky-50 text-sky-900"],
          ["remove", "Credit remover", "border-amber-200 bg-amber-50 text-amber-900"],
          ["deactivate", "Deactivate company", "border-rose-200 bg-rose-50 text-rose-900"],
          ["activate", "Activate company", "border-emerald-200 bg-emerald-50 text-emerald-900"],
          ["history", "Deactivate company history", "border-violet-200 bg-violet-50 text-violet-900"],
        ] as const).map(([key, label, color]) =>
          <button key={key} type="button" aria-pressed={section === key} onClick={() => setSection(key)}
            className={`min-h-16 rounded-2xl border px-4 py-3 text-left text-sm font-semibold shadow-sm transition hover:shadow-md ${color} ${section === key ? "ring-2 ring-indigo-500 ring-offset-2" : ""}`}>{label}</button>)}
      </nav>

      {section === "employees" && <Card className="mb-5 border-sky-200 bg-sky-50/60">
        <div className="mb-4 flex items-center gap-2"><Building2 size={20} className="text-sky-700" /><h2 className="text-lg font-semibold">Employee credits</h2></div>
        <label className="mb-4 block text-sm">Find a company
          <input type="search" className="app-field mt-1" value={companySearch} onChange={(event) => setCompanySearch(event.target.value)} placeholder="Search by name or ID" />
        </label>
        {companiesError && <ErrorNotice error={companiesError} />}
        {!companies && !companiesError && <Spinner label="Loading companies…" />}
        {companies && <div className="flex flex-wrap gap-2" aria-label="Company credit history">
          <button type="button" aria-pressed={selectedCompanyId === null} onClick={() => setSelectedCompanyId(null)} className={`rounded-xl border px-4 py-2 text-sm font-semibold transition-shadow hover:shadow-md ${selectedCompanyId === null ? "border-indigo-600 bg-indigo-600 text-white" : "border-indigo-200 bg-indigo-50 text-indigo-900"}`}>All companies</button>
          {companies.filter((company) => `${company.name} ${company.id}`.toLowerCase().includes(companySearch.trim().toLowerCase())).map((company, index) => (
            <button key={company.id} type="button" aria-pressed={selectedCompanyId === company.id} onClick={() => setSelectedCompanyId(company.id)} className={`rounded-xl border px-4 py-2 text-sm font-semibold transition-shadow hover:shadow-md ${selectedCompanyId === company.id ? "ring-2 ring-indigo-500 ring-offset-2" : ""} ${companyColors[index % companyColors.length]}`}>{company.name}</button>
          ))}
        </div>}
      </Card>}

      {section === "employees" && companies && <Card className="mb-5 border-emerald-200 bg-emerald-50/60">
        <div className="mb-3 flex items-center gap-2"><Users size={20} className="text-emerald-700" /><h2 className="text-lg font-semibold">{selectedCompany?.name || "All companies"} employee credits</h2></div>
        <p className="mb-4 text-sm text-ink-muted">Current employee balances and recorded credit activity.</p>
        {employeesError && <ErrorNotice error={employeesError} />}
        {!employees && !employeesError && <Spinner label="Loading employee credits…" />}
        {employees && (employees.length ? <Table headings={selectedCompanyId ? ["Employee", "Recorded assignments", "Used", "Available"] : ["Company", "Employee", "Recorded assignments", "Used", "Available"]}>
          {employees.map((person) => <tr key={person.id}>{!selectedCompanyId && <td>{person.companyName}</td>}<td>{person.name}</td><td>{person.credits_given}</td><td>{person.credits_used}</td><td>{person.credits_left}</td></tr>)}
        </Table> : <EmptyState>No employees are registered for {selectedCompanyId ? "this company" : "any company"}.</EmptyState>)}
      </Card>}

      {section === "remove" && <Card className="mb-5 border-amber-200 bg-amber-50/60">
        <h2 className="mb-2 text-lg font-semibold">Credit remover</h2>
        <p className="mb-5 text-sm text-ink-muted">Return unused credits from a company pool. Credits held by employees must first be returned by that company’s Admin Company.</p>
        {removalNotice && <div className="app-alert-success mb-4" role="status">{removalNotice}</div>}
        {removalError && <ErrorNotice error={removalError} />}
        {companiesError && <ErrorNotice error={companiesError} />}
        <form className="space-y-4" onSubmit={removeCredits}>
          <label className="app-label" htmlFor="remove-company">Company</label>
          <select id="remove-company" className="app-field" value={removeCompanyId} onChange={(event) => setRemoveCompanyId(event.target.value)} required>
            <option value="">Choose an active company</option>
            {companies?.filter((company) => company.active !== false && company.credit_pool > 0).map((company) =>
              <option key={company.id} value={company.id}>{company.name} — {company.credit_pool} available</option>)}
          </select>
          <label className="app-label" htmlFor="remove-amount">Credits to return</label>
          <input id="remove-amount" name="amount" className="app-field" type="number" min={1} max={companies?.find((company) => company.id === removeCompanyId)?.credit_pool} step={1} required />
          <Button disabled={removalBusy || !removeCompanyId}>Return credits</Button>
        </form>
      </Card>}

      {section === "remove" && <Card className="border-violet-200 bg-violet-50/50">
        <div className="mb-4 flex items-center gap-2"><History size={20} className="text-violet-700" /><h2 className="text-lg font-semibold">{selectedCompany?.name || "All companies"} credit moves</h2></div>
        <form className="mb-5 flex flex-wrap items-end gap-3" onSubmit={applyFilters}>
          {([ ["user_id", "User ID"], ["date_from", "From"], ["date_to", "To"] ] as const).map(([name, label]) => (
            <label key={name} className="text-sm">{label}<input className="app-field mt-1" name={name} type={name.startsWith("date_") ? "date" : "text"} maxLength={200} /></label>
          ))}
          <button className="app-button" type="submit">Filter</button>
        </form>
        {historyError && <ErrorNotice error={historyError} />}
        {!historyError && entries === null && <Spinner label="Loading credit history…" />}
        {entries && (entries.length ? <Table headings={["Time", "Type", "Company", "User", "Amount", "Balance after"]}>
          {entries.map((entry) => <tr key={entry.id}><td>{entry.time}</td><td>{entry.type}</td><td>{companies?.find((company) => company.id === entry.company_id)?.name || entry.company_id}</td><td>{entry.user_id}</td><td>{entry.amount}</td><td>{entry.balance_after}</td></tr>)}
        </Table> : <EmptyState>No credit moves match these filters.</EmptyState>)}
      </Card>}

      {(section === "deactivate" || section === "activate" || section === "history") && <section className="mt-6 grid gap-5" aria-label="Company deactivation">
        {deactivationNotice && <div className="app-alert-success" role="status">{deactivationNotice}</div>}
        {deactivationError && <ErrorNotice error={deactivationError} />}
        {section === "deactivate" && <Card className="border-rose-200 bg-rose-50/60">
          <h2 className="mb-2 text-lg font-semibold">Deactivate company</h2>
          <p className="mb-5 text-sm text-ink-muted">AI Assistant access ends for the company. Its pool and employee credit balances become zero; records and credit history remain.</p>
          <label className="app-label" htmlFor="deactivate-company">Company</label>
          <select id="deactivate-company" className="app-field mb-4" value={deactivateId} onChange={(event) => { setDeactivateId(event.target.value); setConfirmDeactivation(false); }}>
            <option value="">Choose an active company</option>
            {companies?.filter((company) => company.active !== false).map((company) =>
              <option key={company.id} value={company.id}>{company.name}</option>)}
          </select>
          {deactivateId && !confirmDeactivation && <Button type="button" onClick={() => setConfirmDeactivation(true)}>Review deactivation</Button>}
          {deactivateId && confirmDeactivation && <div className="rounded-xl border border-rose-300 bg-white p-4">
            <p className="mb-3 text-sm">Deactivate AI Assistant access for {companies?.find((company) => company.id === deactivateId)?.name}? All unused company and employee credits will be returned.</p>
            <div className="flex flex-wrap gap-2">
              <Button type="button" disabled={deactivationBusy} onClick={() => void deactivateCompany(deactivateId)}>Confirm deactivation</Button>
              <Button type="button" disabled={deactivationBusy} variant="secondary" onClick={() => setConfirmDeactivation(false)}>Cancel</Button>
            </div>
          </div>}
        </Card>}
        {section === "activate" && <Card className="border-emerald-200 bg-emerald-50/60">
          <h2 className="mb-2 text-lg font-semibold">Activate company</h2>
          <p className="mb-5 text-sm text-ink-muted">Restore AI Assistant access for a deactivated company. Its credits remain zero until new credits are assigned.</p>
          <label className="app-label" htmlFor="activate-company">Deactivated company</label>
          <select id="activate-company" className="app-field mb-4" value={activateId} onChange={(event) => setActivateId(event.target.value)}>
            <option value="">Choose a deactivated company</option>
            {companies?.filter((company) => company.active === false).map((company) =>
              <option key={company.id} value={company.id}>{company.name}</option>)}
          </select>
          <Button type="button" disabled={deactivationBusy || !activateId} onClick={() => void activateCompany(activateId)}>Activate company</Button>
        </Card>}
        {section === "history" && <Card className="border-violet-200 bg-violet-50/60">
          <h2 className="mb-3 text-lg font-semibold">Deactivated company history</h2>
          {companies?.some((company) => company.active === false) ?
            <Table headings={["Company", "ID", "Deactivated", "Credits returned", "Current pool", "Action"]}>
              {companies.filter((company) => company.active === false).map((company) =>
                <tr key={company.id}><td>{company.name}</td><td><code>{company.id}</code></td>
                  <td>{company.deactivated_at ? new Date(company.deactivated_at).toLocaleString() : "Not recorded"}</td>
                  <td>{company.returned_credits ?? "Not recorded"}</td>
                  <td>{company.credit_pool}</td>
                  <td>{company.credit_pool > 0 || company.returned_credits === undefined ?
                    <Button type="button" disabled={deactivationBusy} onClick={() => setConfirmCleanupId(company.id)}>Return remaining credits</Button>
                    : "—"}</td></tr>)}
            </Table> : companies ? <EmptyState>No companies have been deactivated.</EmptyState> : <Spinner label="Loading deactivation history..." />}
          {confirmCleanupId && <div className="mt-4 rounded-xl border border-rose-300 bg-white p-4">
            <p className="mb-3 text-sm">Return all remaining credits from this deactivated company and its employees?</p>
            <div className="flex gap-2">
              <Button type="button" disabled={deactivationBusy} onClick={() => void deactivateCompany(confirmCleanupId)}>Confirm return</Button>
              <Button type="button" disabled={deactivationBusy} variant="secondary" onClick={() => setConfirmCleanupId("")}>Cancel</Button>
            </div>
          </div>}
        </Card>}
      </section>}
    </div>
  );
}
