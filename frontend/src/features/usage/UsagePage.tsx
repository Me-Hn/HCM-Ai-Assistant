import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { EmptyState } from "../../components/EmptyState";
import { ErrorNotice } from "../../components/ErrorNotice";
import { Spinner } from "../../components/Spinner";
import { Table } from "../../components/Table";
import { apiRequest, ApiError } from "../../lib/api";

type Filters = {
  company_id: string;
  provider: string;
  model_name: string;
  level: string;
  task_type: string;
  date_from: string;
  date_to: string;
};

type UsageTotals = {
  calls: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  cost_estimate: string;
  unknown_token_calls: number;
  unknown_cost_calls: number;
};

type CompanyModelUsage = {
  company_id: string;
  company_name?: string;
  provider: string;
  model_name: string | null;
  calls: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  cost_estimate: string;
  unknown_token_calls: number;
};

type UsageRow = Omit<CompanyModelUsage, "input_tokens" | "output_tokens" | "total_tokens" | "cost_estimate"> & {
  id: number;
  created_at: string;
  task_type: string;
  level: string;
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
  cost_estimate: string | null;
  success: boolean;
  fallback_used: boolean;
  complexity: string | null;
  classification_reason: string | null;
  routing_reason: string;
  fallback_reason: string | null;
  provider_status: string | null;
};

type UsageSummary = {
  totals: UsageTotals;
  by_company_model: CompanyModelUsage[];
};

type UsageList = {
  items: UsageRow[];
  total: number;
  page: number;
  page_size: number;
};

type CompanyCredits = {
  company_id: string;
  company_name: string;
  employee_count: number;
  credits_used: number;
  operations: number;
};

type EmployeeCredits = {
  employee_id: string;
  employee_name: string;
  credits_used: number;
  operations: number;
  model_usage: { provider: string; model_name: string | null; calls: number; input_tokens: number; output_tokens: number }[];
};

type CompanyCreditDetail = Pick<CompanyCredits, "company_id" | "company_name" | "credits_used" | "operations"> & {
  employees: EmployeeCredits[];
};

const emptyFilters: Filters = {
  company_id: "",
  provider: "",
  model_name: "",
  level: "",
  task_type: "",
  date_from: "",
  date_to: "",
};
const number = new Intl.NumberFormat();

function query(filters: Filters, page?: number): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) {
    if (value.trim()) params.set(key, value.trim());
  }
  if (page !== undefined) params.set("page", String(page));
  const encoded = params.toString();
  return encoded ? `?${encoded}` : "";
}

function creditQuery(filters: Filters, includeCompany = true): string {
  const params = new URLSearchParams();
  if (includeCompany && filters.company_id) params.set("company_id", filters.company_id);
  if (filters.date_from) params.set("date_from", filters.date_from);
  if (filters.date_to) params.set("date_to", filters.date_to);
  return params.size ? `?${params}` : "";
}

function count(value: number | null): string {
  return value === null ? "Unavailable" : number.format(value);
}

export function UsagePage() {
  const [draft, setDraft] = useState<Filters>(emptyFilters);
  const [filters, setFilters] = useState<Filters>(emptyFilters);
  const [page, setPage] = useState(1);
  const [data, setData] = useState<{ summary: UsageSummary; list: UsageList; credits: CompanyCredits[] } | null>(null);
  const [selectedCompany, setSelectedCompany] = useState<CompanyCredits | null>(null);
  const [companyDetail, setCompanyDetail] = useState<CompanyCreditDetail | null>(null);
  const [detailError, setDetailError] = useState<ApiError | null>(null);
  const [selectedEmployee, setSelectedEmployee] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ApiError | null>(null);
  const [revision, setRevision] = useState(0);

  const reload = useCallback(() => setRevision((value) => value + 1), []);

  useEffect(() => {
    const controller = new AbortController();
    setData(null);
    setLoading(true);
    setError(null);
    Promise.all([
      apiRequest<UsageSummary>(`/owner/usage/summary${query(filters)}`, { signal: controller.signal }),
      apiRequest<UsageList>(`/owner/usage${query(filters, page)}`, { signal: controller.signal }),
      apiRequest<CompanyCredits[]>(`/owner/usage/credits${creditQuery(filters)}`, { signal: controller.signal }),
    ]).then(([summary, list, credits]) => {
      if (!controller.signal.aborted) setData({ summary, list, credits });
    }).catch((failure: unknown) => {
      if (!controller.signal.aborted) {
        setData(null);
        setError(failure instanceof ApiError ? failure : new ApiError(0, "Model usage could not be loaded."));
      }
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [filters, page, revision]);

  useEffect(() => {
    if (!selectedCompany) return;
    const controller = new AbortController();
    setCompanyDetail(null);
    setDetailError(null);
    setSelectedEmployee(null);
    apiRequest<CompanyCreditDetail>(
      `/owner/usage/credits/${encodeURIComponent(selectedCompany.company_id)}${creditQuery(filters, false)}`,
      { signal: controller.signal },
    ).then((detail) => {
      if (!controller.signal.aborted) setCompanyDetail(detail);
    }).catch((failure: unknown) => {
      if (!controller.signal.aborted) setDetailError(failure instanceof ApiError ? failure : new ApiError(0, "Employee usage could not be loaded."));
    });
    return () => controller.abort();
  }, [selectedCompany, filters]);

  function applyFilters(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setPage(1);
    setFilters({ ...draft });
  }

  const totals = data?.summary.totals;
  const list = data?.list;
  return (
    <div className="mx-auto max-w-7xl">
      <p className="eyebrow">Product owner</p>
      <h1 className="page-heading">Credit and model usage</h1>
      <p className="mb-6 text-ink-muted">Employee credits are based on charged operations after refunds. Provider calls and token counts are shown separately.</p>

      <Card className="mb-6">
        <h2 className="mb-4 text-lg font-semibold">Filters</h2>
        <form onSubmit={applyFilters} className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {(["company_id", "provider", "model_name", "task_type"] as const).map((key) => (
            <label key={key} className="text-sm font-medium">
              <span className="app-label">{{ company_id: "Company ID", provider: "Provider", model_name: "Model", task_type: "Task" }[key]}</span>
              <input className="app-field" value={draft[key]} onChange={(event) => setDraft({ ...draft, [key]: event.target.value })} maxLength={100} />
            </label>
          ))}
          <label className="text-sm font-medium"><span className="app-label">Level</span>
            <select className="app-field" value={draft.level} onChange={(event) => setDraft({ ...draft, level: event.target.value })}>
              <option value="">All</option><option value="light">Light</option><option value="strong">Strong</option>
              <option value="simple">Simple</option><option value="medium">Medium</option>
              <option value="complex">Complex</option><option value="fallback">Fallback</option>
            </select>
          </label>
          <label className="text-sm font-medium"><span className="app-label">From</span>
            <input className="app-field" type="date" value={draft.date_from} onChange={(event) => setDraft({ ...draft, date_from: event.target.value })} />
          </label>
          <label className="text-sm font-medium"><span className="app-label">To</span>
            <input className="app-field" type="date" value={draft.date_to} onChange={(event) => setDraft({ ...draft, date_to: event.target.value })} />
          </label>
          <div className="flex items-end gap-2"><Button type="submit">Apply filters</Button>
            <Button type="button" variant="secondary" onClick={() => { setDraft(emptyFilters); setFilters(emptyFilters); setPage(1); }}>Clear</Button>
          </div>
        </form>
      </Card>

      {error && <ErrorNotice error={error} retry={reload} />}
      {loading && !data && <Spinner label="Loading model usage…" />}
      {data && <>
        <Card className="mb-6">
          <h2 className="mb-1 text-lg font-semibold">Credits used by company</h2>
          <p className="mb-4 text-sm text-ink-muted">Select a company to see its employees, operations, and available model usage.</p>
          {data.credits.length ? <Table headings={["Company", "Credits used", "Employee operations", "Employees"]}>
            {data.credits.map((row) => <tr key={row.company_id}>
              <td><button type="button" className="font-medium text-primary underline underline-offset-2" onClick={() => setSelectedCompany(row)}>{row.company_name}</button></td>
              <td>{number.format(row.credits_used)}</td><td>{number.format(row.operations)}</td><td>{number.format(row.employee_count)}</td>
            </tr>)}
          </Table> : <EmptyState>No companies match these filters.</EmptyState>}
        </Card>
        <div className="mb-6 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <Card><span className="text-sm text-ink-muted">Calls</span><strong className="mt-2 block text-2xl">{number.format(totals?.calls ?? 0)}</strong></Card>
          <Card><span className="text-sm text-ink-muted">Input tokens</span><strong className="mt-2 block text-2xl">{number.format(totals?.input_tokens ?? 0)}</strong></Card>
          <Card><span className="text-sm text-ink-muted">Output tokens</span><strong className="mt-2 block text-2xl">{number.format(totals?.output_tokens ?? 0)}</strong></Card>
          <Card><span className="text-sm text-ink-muted">Total tokens</span><strong className="mt-2 block text-2xl">{number.format(totals?.total_tokens ?? 0)}</strong></Card>
        </div>
        <Card className="mb-6">
          <h2 className="mb-1 text-lg font-semibold">By company and model</h2>
          <p className="mb-4 text-sm text-ink-muted">Includes all matching calls, across every page.</p>
          {data.summary.by_company_model.length ? <Table headings={["Company", "Provider", "Model", "Calls", "Input tokens", "Output tokens", "Total tokens", "Missing token counts", "Estimated cost"]}>
            {data.summary.by_company_model.map((row) => <tr key={`${row.company_id}:${row.provider}:${row.model_name}`}>
              <td>{row.company_name ?? row.company_id}</td><td>{row.provider}</td><td>{row.model_name ?? "Unavailable"}</td>
              <td>{number.format(row.calls)}</td><td>{number.format(row.input_tokens)}</td><td>{number.format(row.output_tokens)}</td>
              <td>{number.format(row.total_tokens)}</td><td>{number.format(row.unknown_token_calls ?? 0)}</td><td>{row.cost_estimate}</td>
            </tr>)}
          </Table> : <EmptyState>No model calls match these filters.</EmptyState>}
          {!!totals?.unknown_token_calls && <p className="mt-3 text-sm text-ink-muted">{number.format(totals.unknown_token_calls)} call(s) lack provider token counts; token totals include only reported values.</p>}
          {!!totals?.unknown_cost_calls && <p className="mt-3 text-sm text-ink-muted">{number.format(totals.unknown_cost_calls)} call(s) have an unknown cost because token counts or prices were unavailable.</p>}
        </Card>
        <Card>
          <h2 className="mb-4 text-lg font-semibold">Individual calls</h2>
          {list?.items.length ? <Table headings={["Time", "Company", "Task", "Complexity", "Level", "Provider", "Model", "Reason", "Input tokens", "Output tokens", "Total tokens", "Outcome"]}>
            {list.items.map((row) => <tr key={row.id}>
              <td className="whitespace-nowrap">{new Date(row.created_at).toLocaleString()}</td>
              <td>{row.company_name ?? row.company_id}</td><td>{row.task_type}</td><td>{row.complexity ?? "—"}</td><td>{row.level}</td><td>{row.provider}</td><td>{row.model_name ?? "Unavailable"}</td>
              <td>{[row.classification_reason, row.routing_reason, row.fallback_reason].filter(Boolean).join(" · ")}</td>
              <td>{count(row.input_tokens)}</td><td>{count(row.output_tokens)}</td><td>{count(row.total_tokens)}</td>
              <td>{row.provider_status ?? (row.success ? "Success" : "Failed")}{row.fallback_used ? " · Fallback" : ""}</td>
            </tr>)}
          </Table> : <EmptyState>No model calls match these filters.</EmptyState>}
          <div className="mt-4 flex items-center justify-between gap-3 text-sm">
            <Button type="button" variant="secondary" disabled={page <= 1 || loading} onClick={() => setPage(page - 1)}>Previous</Button>
            <span>Page {page} · {number.format(list?.total ?? 0)} calls</span>
            <Button type="button" variant="secondary" disabled={loading || !list || page * list.page_size >= list.total} onClick={() => setPage(page + 1)}>Next</Button>
          </div>
        </Card>
      </>}
      {selectedCompany && <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4" onKeyDown={(event) => { if (event.key === "Escape") setSelectedCompany(null); }}>
        <section role="dialog" aria-modal="true" aria-label={`${selectedCompany.company_name} credit usage`} className="max-h-[90vh] w-full max-w-5xl overflow-y-auto rounded-2xl bg-white p-6 shadow-xl">
          <div className="mb-4 flex items-start justify-between gap-4">
            <div><h2 className="text-xl font-semibold">{selectedCompany.company_name}</h2><p className="text-sm text-ink-muted">Employee credit usage</p></div>
            <Button type="button" variant="secondary" onClick={() => setSelectedCompany(null)}>Close</Button>
          </div>
          {detailError && <ErrorNotice error={detailError} />}
          {!companyDetail && !detailError && <Spinner label="Loading employee usage…" />}
          {companyDetail && <>
            <p className="mb-4 font-medium">{number.format(companyDetail.credits_used)} credits used · {number.format(companyDetail.operations)} operations</p>
            {companyDetail.employees.length ? <Table headings={["Employee", "Employee ID", "Credits used", "Operations", "Model usage"]}>
              {companyDetail.employees.map((employee) => <tr key={employee.employee_id}>
                <td>{employee.employee_name}</td><td>{employee.employee_id}</td>
                <td>{number.format(employee.credits_used)}</td><td>{number.format(employee.operations)}</td>
                <td>{employee.model_usage.length ? <><button type="button" className="font-medium text-primary underline underline-offset-2" aria-expanded={selectedEmployee === employee.employee_id} onClick={() => setSelectedEmployee(selectedEmployee === employee.employee_id ? null : employee.employee_id)}>{selectedEmployee === employee.employee_id ? "Hide models" : "View models"}</button>
                  {selectedEmployee === employee.employee_id && <ul className="mt-2 space-y-1 text-sm">{employee.model_usage.map((model) => <li key={`${model.provider}:${model.model_name}`}>{model.provider} · {model.model_name ?? "Unavailable"}: {number.format(model.calls)} calls, {number.format(model.input_tokens)} input / {number.format(model.output_tokens)} output tokens</li>)}</ul>}</> : "No linked model calls"}</td>
              </tr>)}
            </Table> : <EmptyState>No employees belong to this company.</EmptyState>}
          </>}
        </section>
      </div>}
    </div>
  );
}
