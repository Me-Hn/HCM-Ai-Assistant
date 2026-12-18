import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { EmptyState } from "../../components/EmptyState";
import { ErrorNotice } from "../../components/ErrorNotice";
import { Spinner } from "../../components/Spinner";
import { Table } from "../../components/Table";
import { apiRequest, ApiError } from "../../lib/api";
import type { CompanyPool, GiveCompanyCreditsRequest } from "../../lib/types";
import { positiveWholeNumber } from "../../lib/validation";
import { CREDIT_BALANCE_CHANGED } from "./CreditIndicator";
import { CreditInsightsCard } from "./CreditInsightsCard";

type CreditAction = "insights" | "breakdown" | "assign" | "return";

export function OwnerManageCreditsPage() {
  const [section, setSection] = useState<CreditAction>("insights");
  const [companies, setCompanies] = useState<CompanyPool[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<ApiError | null>(null);
  const [actionError, setActionError] = useState<ApiError | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const pendingAllocations = useRef(new Map<string, { amount: number; key: string }>());
  const pendingReturns = useRef(new Map<string, { amount: number; key: string }>());

  const reload = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      setCompanies(await apiRequest<CompanyPool[]>("/admin/companies"));
    } catch (failure) {
      setLoadError(failure instanceof ApiError ? failure : new ApiError(0, "Companies could not be loaded."));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void reload(); }, [reload]);

  async function assignCredits(event: FormEvent<HTMLFormElement>, companyId: string) {
    event.preventDefault();
    const form = event.currentTarget;
    const amount = positiveWholeNumber(String(new FormData(form).get("amount") || ""));
    const company = companies?.find((item) => item.id === companyId);
    if (!company || company.active === false || amount === null) {
      setActionError(new ApiError(422, "Choose an active company and a positive credit amount."));
      return;
    }
    setBusy(true);
    setActionError(null);
    setNotice(null);
    const prior = pendingAllocations.current.get(companyId);
    const key = prior?.amount === amount ? prior.key : crypto.randomUUID();
    pendingAllocations.current.set(companyId, { amount, key });
    try {
      await apiRequest(`/admin/companies/${encodeURIComponent(companyId)}/credits`, {
        method: "POST", body: { amount } satisfies GiveCompanyCreditsRequest, idempotencyKey: key,
      });
      pendingAllocations.current.delete(companyId);
      form.reset();
      setNotice("Credits added to the company pool.");
      await reload();
      window.dispatchEvent(new Event(CREDIT_BALANCE_CHANGED));
    } catch (failure) {
      if (failure instanceof ApiError && failure.status >= 400 && failure.status < 500)
        pendingAllocations.current.delete(companyId);
      setActionError(failure instanceof ApiError ? failure : new ApiError(0, "Credits could not be added."));
    } finally {
      setBusy(false);
    }
  }

  async function returnCredits(event: FormEvent<HTMLFormElement>, companyId: string) {
    event.preventDefault();
    const form = event.currentTarget;
    const amount = positiveWholeNumber(String(new FormData(form).get("amount") || ""));
    const company = companies?.find((item) => item.id === companyId);
    if (!company || company.active === false || amount === null || amount > company.credit_pool) {
      setActionError(new ApiError(422, "Enter an amount within the active company's available pool."));
      return;
    }
    setBusy(true);
    setActionError(null);
    setNotice(null);
    const prior = pendingReturns.current.get(companyId);
    const key = prior?.amount === amount ? prior.key : crypto.randomUUID();
    pendingReturns.current.set(companyId, { amount, key });
    try {
      await apiRequest(`/admin/companies/${encodeURIComponent(companyId)}/credits/return`, {
        method: "POST", body: { amount } satisfies GiveCompanyCreditsRequest, idempotencyKey: key,
      });
      pendingReturns.current.delete(companyId);
      form.reset();
      setNotice(`${amount} unused credits returned from the company allocation.`);
      await reload();
      window.dispatchEvent(new Event(CREDIT_BALANCE_CHANGED));
    } catch (failure) {
      if (failure instanceof ApiError && failure.status >= 400 && failure.status < 500)
        pendingReturns.current.delete(companyId);
      setActionError(failure instanceof ApiError ? failure : new ApiError(0, "Credits could not be returned."));
    } finally {
      setBusy(false);
    }
  }

  return <div className="mx-auto max-w-6xl">
    <p className="eyebrow">Product owner</p>
    <h1 className="page-heading">Manage Credits</h1>
    <nav aria-label="Manage Credits sections" className="mb-6 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
      {([ ["insights", "Credit insights", "border-sky-200 bg-sky-50 text-sky-900"], ["breakdown", "Credit company breakdown", "border-violet-200 bg-violet-50 text-violet-900"], ["assign", "Assign credit", "border-emerald-200 bg-emerald-50 text-emerald-900"], ["return", "Return credits", "border-amber-200 bg-amber-50 text-amber-900"] ] as const).map(([key, label, color]) =>
        <button key={key} type="button" aria-pressed={section === key} onClick={() => { setSection(key); setActionError(null); setNotice(null); }}
          className={`min-h-16 rounded-2xl border px-4 py-3 text-left text-sm font-semibold shadow-sm transition hover:shadow-md ${color} ${section === key ? "ring-2 ring-indigo-500 ring-offset-2" : ""}`}>{label}</button>)}
    </nav>
    {section === "insights" && <CreditInsightsCard role="product_owner" section="insights" />}
    {section === "breakdown" && <CreditInsightsCard role="product_owner" section="breakdown" />}
    {(section === "assign" || section === "return") && <>
    {notice && <div className="app-alert-success mb-5" role="status">{notice}</div>}
    {actionError && <ErrorNotice error={actionError} />}
    {loadError && <ErrorNotice error={loadError} retry={() => void reload()} />}
    <Card className={section === "assign" ? "border-emerald-200 bg-emerald-50/60" : "border-amber-200 bg-amber-50/60"}>
      <h2 className="mb-2 text-lg font-semibold">{section === "assign" ? "Assign credit to companies" : "Return company credits"}</h2>
      <p className="mb-5 text-sm text-ink-muted">{section === "assign" ? "Add credits to an active company pool." : "Return unused credits from a company pool. Credits assigned to employees must first be returned by its Admin Company."}</p>
      {loading && !companies ? <Spinner label="Loading companies…" /> : companies?.length ?
        <Table headings={["Company", "ID", "Available pool", section === "assign" ? "Assign credit" : "Return credits"]}>
          {companies.map((company, index) => <tr key={company.id}>
            <td>{company.name}{company.active === false ? " (AI inactive)" : ""}</td>
            <td><code>{company.id}</code></td>
            <td>{company.credit_pool}</td>
            <td>{section === "assign" ?
              <form className="flex min-w-48 items-end gap-2" onSubmit={(event) => void assignCredits(event, company.id)}>
                <div><label className="app-label" htmlFor={`assign-${index}`}>Credit amount for {company.name}</label>
                  <input className="app-field" id={`assign-${index}`} name="amount" type="number" min={1} step={1} required /></div>
                <Button disabled={busy || company.active === false}>Assign</Button>
              </form> :
              <form className="flex min-w-48 items-end gap-2" onSubmit={(event) => void returnCredits(event, company.id)}>
                <div><label className="app-label" htmlFor={`return-${index}`}>Credits to return from {company.name}</label>
                  <input className="app-field" id={`return-${index}`} name="amount" type="number" min={1} max={company.credit_pool} step={1} required /></div>
                <Button disabled={busy || company.active === false || company.credit_pool <= 0}>Return</Button>
              </form>}</td>
          </tr>)}
        </Table> : companies ? <EmptyState>No companies are available. Register a company first.</EmptyState> : null}
    </Card>
    </>}
  </div>;
}
