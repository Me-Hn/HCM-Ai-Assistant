import { useEffect, useState } from "react";
import { AlertTriangle } from "lucide-react";
import { apiRequest, ApiError } from "../../lib/api";
import { ErrorNotice } from "../../components/ErrorNotice";
import { Spinner } from "../../components/Spinner";
import { Link } from "react-router-dom";

const format = new Intl.NumberFormat();
const today = new Date();
const iso = (value: Date) => value.toISOString().slice(0, 10);
type Credits = { company_name: string; credits_given: number; credits_used: number; credits_left: number; level: "warning" | "critical" | "empty" | null; new_notification: boolean; failed_actions: { date: string; message: string }[]; refunds: { date: string; credits: number }[]; spike_alerts: { date: string; calls: number }[] };
type Employee = { employee_id: string; employee_name: string; credits_assigned: number; credits_used: number; credits_left: number; level: string | null; new_notification: boolean };
type Day = { date: string; credits_used: number };

export function LowCreditBanner() {
  const [credits, setCredits] = useState<Credits | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    apiRequest<Credits>("/usage/company/credits", { signal: controller.signal }).then(setCredits).catch(() => {});
    return () => controller.abort();
  }, []);
  if (!credits?.level) return null;
  const message = credits.level === "empty" ? "No credits left. Ask your product owner for more." :
    credits.level === "critical" ? `Credits almost finished. ${format.format(credits.credits_left)} left. Assistant will stop at 0.` :
    `Credits are running low. ${format.format(credits.credits_left)} left.`;
  return <div className={`mx-5 mt-4 rounded-xl border p-4 ${credits.level === "warning" ? "border-amber-300 bg-amber-50 text-amber-900" : "border-red-300 bg-red-50 text-red-900"}`} role="alert"><AlertTriangle className="mr-2 inline" size={18} /><strong>{credits.new_notification ? "New notification — " : ""}{credits.level === "empty" ? "No credits" : credits.level === "critical" ? "Critical credits" : "Low credits"}:</strong> {message}</div>;
}

export function CompanyUsagePage() {
  const [start, setStart] = useState(iso(new Date(today.getTime() - 6 * 86400000)));
  const [end, setEnd] = useState(iso(today));
  const [range, setRange] = useState({ start, end });
  const [data, setData] = useState<{ credits: Credits; employees: Employee[]; days: Day[] } | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    setData(null); setError(null);
    const params = new URLSearchParams({ date_from: range.start, date_to: range.end });
    Promise.all([
      apiRequest<Credits>(`/usage/company/credits?${params}`, { signal: controller.signal }),
      apiRequest<Employee[]>(`/usage/company/employees?${params}`, { signal: controller.signal }),
      apiRequest<Day[]>(`/usage/company/timeseries?${params}`, { signal: controller.signal }),
    ]).then(([credits, employees, days]) => setData({ credits, employees, days }))
      .catch((failure: unknown) => { if (!controller.signal.aborted) setError(failure instanceof ApiError ? failure : new ApiError(0, "Credit usage could not be loaded.")); });
    return () => controller.abort();
  }, [range]);
  const card = "rounded-2xl border border-border bg-white p-5 shadow-sm";
  const max = Math.max(...(data?.days.map(day => day.credits_used) || []), 1);
  return <div className="mx-auto max-w-6xl space-y-5 px-4 py-6"><div className="flex flex-wrap justify-between gap-3"><div><h1 className="text-3xl font-bold">Credit usage</h1><p className="text-ink-muted">Your company’s assistant credits.</p></div><form className="flex gap-2" onSubmit={event => { event.preventDefault(); setRange({ start, end }); }}><input aria-label="From date" type="date" className="app-field w-auto" value={start} onChange={event => setStart(event.target.value)} required /><input aria-label="To date" type="date" className="app-field w-auto" value={end} onChange={event => setEnd(event.target.value)} required /><button className="app-button">Apply</button></form></div>
    {error && <ErrorNotice error={error} />}{!data && !error && <Spinner label="Loading credit usage…" />}
    {data && <>{data.credits.new_notification && data.credits.level && <p className="rounded-xl border border-amber-200 bg-amber-50 p-3" role="status"><AlertTriangle className="mr-2 inline" size={16} />New {data.credits.level} credit notification.</p>}<section className={card}><p className="text-sm text-ink-muted">Credits left now</p><p className="mt-2 text-4xl font-bold">{format.format(data.credits.credits_left)}</p><p className="mt-2 text-sm text-ink-muted">For selected dates: {format.format(data.credits.credits_given)} given · {format.format(data.credits.credits_used)} used</p></section>
      {data.credits.spike_alerts?.map(item => <p key={item.date} className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-amber-900"><AlertTriangle className="mr-2 inline" size={16} />Usage spike on {item.date}: {format.format(item.calls)} calls.</p>)}
      <section className={card}><h2 className="mb-4 text-lg font-semibold">Credits used over time</h2>{data.days.length ? <div className="flex h-48 items-end gap-2">{data.days.map(day => <div key={day.date} className="flex min-w-0 flex-1 flex-col items-center gap-1"><span className="text-xs">{format.format(day.credits_used)}</span><div className="w-full rounded-t bg-accent" style={{ height: `${Math.max(day.credits_used / max * 140, 3)}px` }} /><span className="truncate text-xs text-ink-muted">{day.date.slice(5)}</span></div>)}</div> : <p className="text-ink-muted">No credits used in this period.</p>}</section>
      <section className={card}><h2 className="mb-4 text-lg font-semibold">Employees</h2><div className="overflow-x-auto"><table className="w-full text-left text-sm"><thead><tr className="border-b text-ink-muted"><th className="py-2">Name</th><th>Assigned</th><th>Used</th><th>Left now</th><th>Action</th></tr></thead><tbody>{data.employees.map(person => <tr key={person.employee_id} className="border-b"><td className="py-3">{person.employee_name} {person.level && <span className="ml-2 text-amber-800"><AlertTriangle className="inline" size={14} /> {person.new_notification ? "New notification: " : ""}{person.level}</span>}</td><td>{format.format(person.credits_assigned)}</td><td>{format.format(person.credits_used)}</td><td>{format.format(person.credits_left)}</td><td><Link className="font-semibold text-accent underline" to="/credits">Give credits</Link></td></tr>)}</tbody></table></div></section>
      <div className="grid gap-4 md:grid-cols-2"><section className={card}><h2 className="mb-3 font-semibold">Failed actions</h2>{data.credits.failed_actions.length ? data.credits.failed_actions.map((item, index) => <p key={index} className="py-1">{item.date}: {item.message}</p>) : <p className="text-ink-muted">No failed actions.</p>}</section><section className={card}><h2 className="mb-3 font-semibold">Refunds</h2>{data.credits.refunds.length ? data.credits.refunds.map((item, index) => <p key={index} className="py-1">{item.date}: {format.format(item.credits)} credits returned</p>) : <p className="text-ink-muted">No refunds.</p>}</section></div>
    </>}
  </div>;
}
