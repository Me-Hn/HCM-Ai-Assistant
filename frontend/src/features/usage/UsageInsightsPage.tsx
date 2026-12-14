import { useEffect, useState, type FormEvent } from "react";
import { AlertTriangle, ChevronDown, ChevronRight } from "lucide-react";
import { apiRequest, ApiError } from "../../lib/api";
import { ErrorNotice } from "../../components/ErrorNotice";
import { Spinner } from "../../components/Spinner";

const number = new Intl.NumberFormat();
const today = new Date();
const weekAgo = new Date(today.getTime() - 6 * 86400000);
const iso = (value: Date) => value.toISOString().slice(0, 10);

type Filters = { date_from: string; date_to: string; company: string; provider: string; failed_only: boolean };
type Summary = { calls: number; total_tokens: number; failed_calls: number; credits_used: number; missing_token_calls: number; company_names: Record<string, string>; previous: { calls: number; total_tokens: number; failed_calls: number; credits_used: number } };
type Point = { date: string; calls: number };
type Company = { company_id: string; company_name: string; calls: number };
type Failure = { reason: string; calls: number };
type Provider = { provider: string; calls: number };
type Fallback = { count: number; reasons: Failure[] };
type Alert = { type: string; company_id: string; company_name: string; level?: string; credits_left?: number; date?: string; calls?: number };
type ModelDetail = { provider: string; model_name: string | null; calls: number; tokens: number; failed: number; credits: number; missing_token_calls: number; missing_calls?: { id: number; date: string; failed: boolean }[] };
type Detail = { company_id: string; company_name: string; calls: number; tokens: number; failed: number; credits: number; models: ModelDetail[] };
type Data = { summary: Summary; timeseries: Point[]; top: Company[]; failures: Failure[]; providers: Provider[]; fallbacks: Fallback; alerts: Alert[]; details: Detail[] };

function query(filters: Filters) {
  const params = new URLSearchParams();
  params.set("date_from", filters.date_from);
  params.set("date_to", filters.date_to);
  if (filters.company) params.set("company", filters.company);
  if (filters.provider) params.set("provider", filters.provider);
  if (filters.failed_only) params.set("failed_only", "true");
  return `?${params}`;
}

function trend(current: number, previous: number) {
  if (previous === 0) return current === 0 ? "No change from previous period" : "New in this period";
  const change = Math.round(((current - previous) / previous) * 100);
  return `${change > 0 ? "+" : ""}${change}% vs previous period`;
}

function LineChart({ points }: { points: Point[] }) {
  if (!points.length) return <p className="text-ink-muted">No calls in this period.</p>;
  const max = Math.max(...points.map((point) => point.calls), 1);
  const path = points.map((point, index) => {
    const x = points.length === 1 ? 50 : (index / (points.length - 1)) * 100;
    const y = 90 - (point.calls / max) * 75;
    return `${index === 0 ? "M" : "L"} ${x} ${y}`;
  }).join(" ");
  return <div>
    <svg viewBox="0 0 100 100" preserveAspectRatio="none" className="h-56 w-full" role="img" aria-label="Calls per day line chart">
      <path d="M 0 90 L 100 90" stroke="#e5ded2" strokeWidth="0.5" />
      <path d={path} fill="none" stroke="#6345b7" strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
      {points.map((point, index) => <circle key={point.date} cx={points.length === 1 ? 50 : (index / (points.length - 1)) * 100} cy={90 - (point.calls / max) * 75} r="1.4" fill="#6345b7" />)}
    </svg>
    <div className="flex justify-between text-xs text-ink-muted"><span>{points[0].date}</span><span>{points[points.length - 1]?.date}</span></div>
  </div>;
}

export function UsageInsightsPage() {
  const [draft, setDraft] = useState<Filters>({ date_from: iso(weekAgo), date_to: iso(today), company: "", provider: "", failed_only: false });
  const [filters, setFilters] = useState(draft);
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [missingOnly, setMissingOnly] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    setData(null);
    setError(null);
    const suffix = query(filters);
    Promise.all([
      apiRequest<Summary>(`/usage/admin/summary${suffix}`, { signal: controller.signal }),
      apiRequest<Point[]>(`/usage/admin/timeseries${suffix}`, { signal: controller.signal }),
      apiRequest<Company[]>(`/usage/admin/top-companies${suffix}`, { signal: controller.signal }),
      apiRequest<Failure[]>(`/usage/admin/failures${suffix}`, { signal: controller.signal }),
      apiRequest<Provider[]>(`/usage/admin/providers${suffix}`, { signal: controller.signal }),
      apiRequest<Fallback>(`/usage/admin/fallbacks${suffix}`, { signal: controller.signal }),
      apiRequest<Alert[]>(`/usage/admin/alerts${suffix}`, { signal: controller.signal }),
      apiRequest<Detail[]>(`/usage/admin/details${suffix}`, { signal: controller.signal }),
    ]).then(([summary, timeseries, top, failures, providers, fallbacks, alerts, details]) => {
      if (!controller.signal.aborted) setData({ summary, timeseries, top, failures, providers, fallbacks, alerts, details });
    }).catch((failure: unknown) => {
      if (!controller.signal.aborted) setError(failure instanceof ApiError ? failure : new ApiError(0, "Usage insights could not be loaded."));
    });
    return () => controller.abort();
  }, [filters]);
  function apply(event: FormEvent<HTMLFormElement>) { event.preventDefault(); setMissingOnly(false); setFilters(draft); }
  const card = "rounded-2xl border border-[#eae1d2] bg-white p-5 shadow-sm";
  return <div className="mx-auto max-w-7xl space-y-5 px-4 py-6">
    <div className="flex flex-wrap items-end justify-between gap-4"><div><h1 className="text-3xl font-bold">Usage</h1><p className="text-ink-muted">See how companies use the AI assistant.</p></div>
      <form onSubmit={apply} className="flex flex-wrap gap-2" aria-label="Usage filters">
        <input aria-label="From date" className="app-field w-auto" type="date" value={draft.date_from} onChange={event => setDraft({ ...draft, date_from: event.target.value })} required />
        <input aria-label="To date" className="app-field w-auto" type="date" value={draft.date_to} onChange={event => setDraft({ ...draft, date_to: event.target.value })} required />
        <select aria-label="Company" className="app-field w-auto" value={draft.company} onChange={event => setDraft({ ...draft, company: event.target.value })}><option value="">All companies</option>{Object.entries(data?.summary.company_names || {}).map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select>
        <select aria-label="Provider" className="app-field w-auto" value={draft.provider} onChange={event => setDraft({ ...draft, provider: event.target.value })}><option value="">All providers</option>{data?.providers.map(item => <option key={item.provider} value={item.provider}>{item.provider}</option>)}</select>
        <label className="flex items-center gap-2 rounded-lg border px-3"><input type="checkbox" checked={draft.failed_only} onChange={event => setDraft({ ...draft, failed_only: event.target.checked })} />Failed only</label>
        <button className="app-button">Apply</button>
      </form></div>
    {error && <ErrorNotice error={error} />}{!data && !error && <Spinner label="Loading usage insights…" />}
    {data && <>
      {data.summary.missing_token_calls > 0 && <div className="flex flex-wrap justify-between gap-2 rounded-xl border border-amber-200 bg-amber-50 p-4 text-amber-900" role="status"><span><AlertTriangle className="mr-2 inline" size={18} /> <strong>Data check:</strong> {number.format(data.summary.missing_token_calls)} calls have no token counts. Token totals exclude these calls.</span><button className="underline" onClick={() => { setMissingOnly(true); document.getElementById("usage-details")?.scrollIntoView?.(); }}>View these calls</button></div>}
      <div className="grid gap-4 md:grid-cols-4">{([ ["Total calls", data.summary.calls, data.summary.previous.calls], ["Total tokens", data.summary.total_tokens, data.summary.previous.total_tokens], ["Failed calls", data.summary.failed_calls, data.summary.previous.failed_calls], ["Credits used", data.summary.credits_used, data.summary.previous.credits_used] ] as const).map(([label, value, previous]) => <div className={card} key={label}><p className="text-sm text-ink-muted">{label}</p><p className="mt-2 text-3xl font-bold">{number.format(value)}</p><p className="mt-2 text-sm text-[#4b5fa8]">{trend(value, previous)}</p></div>)}</div>
      <div className="grid gap-4 lg:grid-cols-3"><section className={`${card} lg:col-span-2`}><h2 className="mb-4 text-lg font-semibold">Usage over time <span className="float-right text-sm font-normal text-ink-muted">Calls per day</span></h2><LineChart points={data.timeseries} /></section><section className={card}><h2 className="mb-4 text-lg font-semibold">Top companies</h2><div className="space-y-4">{data.top.map(item => <div key={item.company_id}><div className="flex justify-between text-sm"><span>{item.company_name}</span><span>{number.format(item.calls)} calls</span></div><div className="mt-1 h-2 rounded-full bg-[#eee7d8]"><div className="h-full rounded-full bg-[#6345b7]" style={{ width: `${data.top[0] ? item.calls / data.top[0].calls * 100 : 0}%` }} /></div></div>)}</div></section></div>
      <div className="grid gap-4 lg:grid-cols-3"><section className={card}><h2 className="mb-3 text-lg font-semibold">Why calls failed</h2>{data.failures.length ? data.failures.map(item => <div className="flex justify-between py-1" key={item.reason}><span>{item.reason}</span><strong className="rounded-full bg-red-100 px-2 text-red-800">{item.calls}</strong></div>) : <p className="text-ink-muted">No failed calls.</p>}</section><section className={card}><h2 className="mb-3 text-lg font-semibold">Provider share</h2>{data.providers.map(item => <div className="flex justify-between py-1" key={item.provider}><span>{item.provider}</span><span>{data.summary.calls ? Math.round(item.calls / data.summary.calls * 100) : 0}%</span></div>)}</section><section className={card}><h2 className="mb-3 text-lg font-semibold">Fallbacks and alerts</h2><p className="mb-3">Backup model used <strong>{number.format(data.fallbacks.count)}</strong> times.</p>{data.alerts.map((item, index) => <p className="mb-2 rounded-lg bg-amber-50 p-2 text-sm" key={`${item.company_id}-${item.type}-${index}`}><AlertTriangle className="mr-1 inline" size={15} /> {item.type === "low_credits" ? `${item.company_name}: ${item.level} credits (${item.credits_left} left)` : `${item.company_name}: usage spike on ${item.date}`}</p>)}</section></div>
      <section className={card} id="usage-details"><h2 className="mb-4 text-lg font-semibold">Details</h2>{missingOnly && <button className="mb-3 text-sm underline" onClick={() => setMissingOnly(false)}>Show all calls</button>}<div className="overflow-x-auto"><table className="w-full text-left text-sm"><thead><tr className="border-b text-ink-muted"><th className="py-2">Company / model</th><th>Calls</th><th>Tokens</th><th>Failed</th><th>Credits</th></tr></thead><tbody>{data.details.filter(group => !missingOnly || group.models.some(model => model.missing_token_calls)).map(group => <FragmentDetail key={group.company_id} group={group} expanded={expanded === group.company_id || missingOnly} toggle={() => setExpanded(expanded === group.company_id ? null : group.company_id)} missingOnly={missingOnly} />)}</tbody></table></div></section>
    </>}
  </div>;
}

function FragmentDetail({ group, expanded, toggle, missingOnly }: { group: Detail; expanded: boolean; toggle: () => void; missingOnly: boolean }) {
  return <><tr className="border-b font-semibold"><td className="py-3"><button className="flex items-center gap-2" aria-expanded={expanded} onClick={toggle}>{expanded ? <ChevronDown size={16} /> : <ChevronRight size={16} />}{group.company_name}</button></td><td>{group.calls}</td><td>{number.format(group.tokens)}</td><td>{group.failed}</td><td>{number.format(group.credits)}</td></tr>{expanded && group.models.filter(model => !missingOnly || model.missing_token_calls).map(model => <tr className="border-b bg-[#faf7f1]" key={`${model.provider}-${model.model_name}`}><td className="py-2 pl-8">{model.provider} · {model.model_name || "Unknown model"}{model.missing_token_calls > 0 && <span className="ml-2 text-amber-800">{model.missing_token_calls} without tokens</span>}{missingOnly && model.missing_calls?.map(call => <span key={call.id} className="block text-xs text-ink-muted">Call #{call.id} · {call.date}{call.failed ? " · failed" : ""}</span>)}</td><td>{model.calls}</td><td>{number.format(model.tokens)}</td><td>{model.failed > 0 ? <span className="rounded-full bg-red-100 px-2 text-red-800">{model.failed} failed</span> : "0"}</td><td>{number.format(model.credits)}</td></tr>)}</>;
}
