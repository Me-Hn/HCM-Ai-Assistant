import { useEffect, useState } from "react";
import { Activity, ArrowDownRight, Coins, Users, Wallet } from "lucide-react";
import { apiRequest, ApiError } from "../../lib/api";
import type { Role } from "../../lib/roles";
import { Card } from "../../components/Card";
import { ErrorNotice } from "../../components/ErrorNotice";
import { Spinner } from "../../components/Spinner";
import { CREDIT_BALANCE_CHANGED } from "./CreditIndicator";
import type { CompanyPool } from "../../lib/types";

type UsagePoint = { credits_used: number; date?: string; month?: string };
type CreditSummary = {
  role: Role;
  assigned: number;
  available: number;
  employee_available: number;
  recorded_allocations: number;
  scope_company_id: string | null;
  consumed: number;
  daily: { date: string; credits_used: number }[];
  monthly: { month: string; credits_used: number }[];
};

const format = new Intl.NumberFormat();

function CreditDonut({ available, held, consumed, role }: {
  available: number; held: number; consumed: number; role: "credit_manager" | "product_owner";
}) {
  const [selected, setSelected] = useState<"pool" | "employees" | "consumed">("pool");
  const total = available + held + consumed;
  const circumference = 2 * Math.PI * 72;
  const poolLabel = role === "credit_manager" ? "In company pool" : "In company pools";
  const slices = [
    { key: "pool", label: poolLabel, value: available, color: "bg-sky-500", stroke: "#0ea5e9", detail: "Credits ready to distribute." },
    { key: "employees", label: "With employees", value: held, color: "bg-violet-500", stroke: "#8b5cf6", detail: "Credits currently held by employees." },
    { key: "consumed", label: "Consumed", value: consumed, color: "bg-orange-500", stroke: "#f97316", detail: "Net charges after refunds." },
  ] as const;
  const focused = slices.find((slice) => slice.key === selected)!;
  const percentage = total ? focused.value / total * 100 : 0;
  const percentageLabel = percentage > 0 && percentage < 0.1 ? "<0.1%" : `${percentage.toFixed(1)}%`;
  return (
    <section className="rounded-2xl border border-violet-200 bg-violet-50/70 p-5">
      <h3 className="text-base font-semibold text-ink">Company credit breakdown</h3>
      <p className="mt-1 text-sm text-ink-muted">The ring shows the share in company pools, with employees, and consumed. Select a value to inspect it.</p>
      <div className="mt-5 flex flex-wrap items-center justify-center gap-7 sm:justify-start">
        <div className="relative h-44 w-44 shrink-0" role="img" aria-label={`${poolLabel}: ${available}; with employees: ${held}; consumed: ${consumed}`}>
          <svg viewBox="0 0 176 176" className="h-full w-full -rotate-90" aria-hidden="true">
            <circle cx="88" cy="88" r="72" fill="none" stroke="#e2e8f0" strokeWidth="24" />
            {total > 0 && slices.map((slice, index) => {
              const before = slices.slice(0, index).reduce((sum, item) => sum + item.value, 0);
              return <circle key={slice.key} cx="88" cy="88" r="72" fill="none" stroke={slice.stroke} strokeWidth="24"
                strokeDasharray={`${slice.value / total * circumference} ${circumference}`}
                strokeDashoffset={-before / total * circumference} />;
            })}
          </svg>
          <div className="absolute inset-[22%] flex flex-col items-center justify-center rounded-full bg-white text-center shadow-inner">
            <strong className="text-2xl font-bold text-ink">{percentageLabel}</strong>
            <span className="px-1 text-center text-xs text-ink-muted">{focused.label}</span>
          </div>
        </div>
        <div className="min-w-[180px] flex-1 space-y-3 text-sm">
          {slices.map((item) => (
            <button key={item.key} type="button" aria-pressed={selected === item.key} onClick={() => setSelected(item.key)} className={`flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left transition-colors hover:bg-white/80 ${selected === item.key ? "bg-white shadow-sm ring-1 ring-violet-200" : ""}`}>
              <span className={`h-3 w-3 rounded-full ${item.color}`} aria-hidden="true" />
              <span className="flex-1 text-ink-muted">{item.label}</span>
              <strong className="tabular-nums text-ink">{format.format(item.value)}</strong>
            </button>
          ))}
        </div>
      </div>
      <p className="mt-4 text-sm text-ink-muted" role="status">{focused.detail} {format.format(focused.value)} of {format.format(total)} total credits ({percentageLabel}).</p>
      {role === "product_owner" && available / total > 0.95 && held + consumed > 0 && <div className="mt-4 rounded-xl border border-violet-200 bg-white p-3">
        <p className="mb-2 text-xs font-semibold text-ink">Credits outside company pools: {format.format(held + consumed)}</p>
        <div className="flex h-3 overflow-hidden rounded-full bg-slate-100" role="img" aria-label={`${held} credits with employees and ${consumed} credits consumed outside company pools`}>
          <span className="bg-violet-500" style={{ width: `${held / (held + consumed) * 100}%` }} />
          <span className="bg-orange-500" style={{ width: `${consumed / (held + consumed) * 100}%` }} />
        </div>
        <p className="mt-2 text-xs text-ink-muted">This bar enlarges only the credits outside company pools; the donut above keeps the true share of all credits.</p>
      </div>}
      {slices.some((slice) => slice.value > 0 && total && slice.value / total < 0.01) &&
        <p className="mt-2 text-xs text-ink-muted">Very small slices may be hard to see; select a category to read its exact value.</p>}
    </section>
  );
}

function UsageChart({ title, points, period }: { title: string; points: UsagePoint[]; period: "day" | "month" }) {
  const max = Math.max(1, ...points.map((point) => point.credits_used));
  return (
    <section className={`rounded-2xl border p-4 sm:p-5 ${period === "day" ? "border-emerald-200 bg-emerald-50/70" : "border-amber-200 bg-amber-50/70"}`}>
      <h3 className="mb-4 text-sm font-semibold text-ink">{title}</h3>
      {points.length ? (
        <div className="overflow-x-auto">
          <div className="flex h-40 min-w-[310px] items-end gap-2 border-b border-border pb-1">
            {points.map((point) => {
              const key = period === "day" ? point.date! : point.month!;
              const label = period === "day" ? key.slice(5) : key;
              return (
                <div key={key} className="flex h-full min-w-0 flex-1 flex-col items-center justify-end gap-1" role="img" aria-label={`${key}: ${point.credits_used} credits used`} title={`${key}: ${point.credits_used} credits used`}>
                  <span className="text-xs font-semibold tabular-nums text-ink">{format.format(point.credits_used)}</span>
                  <span className={`w-full max-w-11 rounded-t-lg ${period === "day" ? "bg-emerald-500" : "bg-amber-500"}`} style={{ height: `${point.credits_used ? Math.max(6, point.credits_used / max * 100) : 3}%` }} aria-hidden="true" />
                  <span className="truncate text-[11px] text-ink-muted">{label}</span>
                </div>
              );
            })}
          </div>
        </div>
      ) : (
        <p className="text-sm text-ink-muted">No usage records are available.</p>
      )}
    </section>
  );
}

export function CreditInsightsCard({ role, section = "all" }: { role: Role; section?: "all" | "insights" | "breakdown" }) {
  const [data, setData] = useState<CreditSummary | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [companies, setCompanies] = useState<CompanyPool[]>([]);
  const [companiesError, setCompaniesError] = useState<ApiError | null>(null);
  const [selectedCompanyId, setSelectedCompanyId] = useState("");
  const visibleData = data?.role === role && (role !== "product_owner" || data.scope_company_id === (selectedCompanyId || null)) ? data : null;

  useEffect(() => {
    if (role !== "product_owner") return;
    let active = true;
    void apiRequest<CompanyPool[]>("/admin/companies")
      .then((rows) => { if (active) { setCompanies(rows); setCompaniesError(null); } })
      .catch((failure) => { if (active) setCompaniesError(failure instanceof ApiError ? failure : new ApiError(0, "Company choices could not be loaded.")); });
    return () => { active = false; };
  }, [role]);

  useEffect(() => {
    let active = true;
    async function refresh() {
      try {
        const path = role === "product_owner" && selectedCompanyId ? `/usage/credit-summary?company_id=${encodeURIComponent(selectedCompanyId)}` : "/usage/credit-summary";
        const summary = await apiRequest<CreditSummary>(path);
        if (active) {
          if (summary.role !== role) throw new ApiError(403, "Credit insights are unavailable for this role.");
          setData(summary);
          setError(null);
        }
      } catch (failure) {
        if (active) {
          setData(null);
          setError(failure instanceof ApiError ? failure : new ApiError(0, "Credit insights could not be loaded."));
        }
      }
    }
    void refresh();
    window.addEventListener(CREDIT_BALANCE_CHANGED, refresh);
    return () => {
      active = false;
      window.removeEventListener(CREDIT_BALANCE_CHANGED, refresh);
    };
  }, [role, selectedCompanyId]);

  const assignedLabel = role === "employee" ? "Assigned to you" : role === "credit_manager" ? "Granted to company" : "Granted to companies";
  const availableLabel = role === "employee" ? "Available to you" : role === "credit_manager" ? "Company pool available" : "Company pools available";
  const held = visibleData?.employee_available ?? 0;
  return (
    <Card className="mb-6 border-sky-200 bg-slate-50/80">
      <div className="mb-5 flex items-center gap-3">
        <span className="rounded-xl bg-accent-soft p-2.5 text-accent"><Activity size={21} /></span>
        <div>
          <h2 className="text-lg font-semibold">{section === "breakdown" ? "Company credit breakdown" : "Credit insights"}</h2>
          <p className="text-sm text-ink-muted">Current balances and usage from your authorized credit records.</p>
        </div>
      </div>
      {role === "product_owner" && <label className="mb-5 block max-w-sm text-sm font-medium text-ink">View company credits
        <select className="app-field mt-1" value={selectedCompanyId} onChange={(event) => setSelectedCompanyId(event.target.value)}>
          <option value="">All companies</option>
          {companies.map((company) => <option key={company.id} value={company.id}>{company.name}</option>)}
        </select>
      </label>}
      {companiesError && <ErrorNotice error={companiesError} />}
      {error && <ErrorNotice error={error} />}
      {!visibleData && !error && <Spinner label="Loading credit insights…" />}
      {visibleData && (
        <>
          {section !== "breakdown" && <div className={`mb-5 grid gap-3 sm:grid-cols-2 ${role === "employee" ? "lg:grid-cols-3" : "lg:grid-cols-4"}`}>
            {[
              { label: assignedLabel, value: visibleData.recorded_allocations, Icon: Coins, color: "border-indigo-200 bg-indigo-50 text-indigo-700" },
              { label: availableLabel, value: visibleData.available, Icon: Wallet, color: "border-sky-200 bg-sky-50 text-sky-700" },
              { label: "Consumed credits", value: visibleData.consumed, Icon: ArrowDownRight, color: "border-orange-200 bg-orange-50 text-orange-700" },
              ...(role === "employee" ? [] : [{ label: "With employees", value: held, Icon: Users, color: "border-violet-200 bg-violet-50 text-violet-700" }]),
            ].map(({ label, value, Icon, color }) => (
              <div key={label} className={`rounded-2xl border p-4 ${color}`}>
                <Icon size={19} className="mb-3" aria-hidden="true" />
                <p className="text-sm text-ink-muted">{label}</p>
                <p className="mt-1 text-2xl font-bold tabular-nums text-ink">{format.format(value)}</p>
              </div>
            ))}
          </div>}
          {role !== "employee" && section !== "insights" && <div className="mb-5"><CreditDonut role={role} available={visibleData.available} held={held} consumed={visibleData.consumed} /></div>}
          {section !== "insights" && visibleData.assigned !== visibleData.recorded_allocations &&
            <p className="mb-5 text-xs text-ink-muted">Current balances plus net usage total {format.format(visibleData.assigned)} credits, while the credit history records {format.format(visibleData.recorded_allocations)} credits granted. Opening balances or adjustments may account for the difference.</p>}
          {section !== "breakdown" && <div className="grid gap-4 lg:grid-cols-2">
            <UsageChart title="Daily usage · last 7 days" points={visibleData.daily} period="day" />
            <UsageChart title="Monthly usage · last 6 months" points={visibleData.monthly} period="month" />
          </div>}
        </>
      )}
    </Card>
  );
}
