import { useEffect, useState, type CSSProperties } from "react";
import {
  Activity,
  ArrowUpRight,
  BookOpenText,
  Building2,
  CircleAlert,
  Coins,
  RefreshCw,
  Sparkles,
  UsersRound,
  Wallet,
  type LucideIcon,
} from "lucide-react";
import { Link } from "react-router-dom";
import { EmptyState } from "../../components/EmptyState";
import { ErrorNotice } from "../../components/ErrorNotice";
import { Spinner } from "../../components/Spinner";
import { apiRequest, ApiError } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import type { Role } from "../../lib/roles";
import type {
  CompanyEmployee,
  CompanyPool,
  CreditBalance,
  Policy,
} from "../../lib/types";
import "./overview.css";

type OwnerData = { role: "product_owner"; companies: CompanyPool[] };
type AdminData = {
  role: "credit_manager";
  pools: CompanyPool[];
  employees: CompanyEmployee[];
  policies: Policy[];
};
type EmployeeData = {
  role: "employee";
  balance: CreditBalance;
  prices: Record<string, number>;
};
type OverviewData = OwnerData | AdminData | EmployeeData;

const number = (value: number) => new Intl.NumberFormat("en-US").format(value);
const activePolicies = (policies: Policy[]) =>
  policies.filter((policy) => policy.status === "active").length;

async function loadOverview(role: Role, signal: AbortSignal): Promise<OverviewData> {
  const options = { signal };
  if (role === "product_owner") {
    return {
      role,
      companies: await apiRequest<CompanyPool[]>("/admin/companies", options),
    };
  }
  if (role === "credit_manager") {
    const [pools, employees, policies] = await Promise.all([
      apiRequest<CompanyPool[]>("/credits/pool", options),
      apiRequest<CompanyEmployee[]>("/company/employees", options),
      apiRequest<Policy[]>("/policies", options),
    ]);
    return { role, pools, employees, policies };
  }
  const [balance, prices] = await Promise.all([
    apiRequest<CreditBalance>("/credits/me", options),
    apiRequest<Record<string, number>>("/credits/prices", options),
  ]);
  return { role, balance, prices };
}

function MetricCard({
  label,
  value,
  note,
  Icon,
  tone,
}: {
  label: string;
  value: string;
  note: string;
  Icon: LucideIcon;
  tone: "violet" | "mint" | "amber" | "rose";
}) {
  return (
    <section className={`overview-metric overview-metric-${tone}`}>
      <div className="overview-metric-top">
        <span className="overview-icon" aria-hidden="true"><Icon size={21} strokeWidth={1.8} /></span>
        <span className="overview-metric-label">{label}</span>
      </div>
      <strong className="overview-metric-value">{value}</strong>
      <p className="overview-metric-note">{note}</p>
    </section>
  );
}

function PanelHeading({ title, note }: { title: string; note: string }) {
  return (
    <div className="overview-panel-heading">
      <h3>{title}</h3>
      <p>{note}</p>
    </div>
  );
}

function OwnerInsights({ companies }: OwnerData) {
  const low = companies.filter((company) => company.credit_pool < 100).length;
  const zero = companies.filter((company) => company.credit_pool === 0).length;
  const total = companies.reduce((sum, company) => sum + company.credit_pool, 0);
  const healthyPercent = companies.length
    ? Math.round(((companies.length - low) / companies.length) * 100)
    : 0;
  const lowest = [...companies]
    .filter((company) => company.credit_pool < 100)
    .sort((a, b) => a.credit_pool - b.credit_pool)
    .slice(0, 5);
  const ringStyle = {
    background: `conic-gradient(#7042a9 ${healthyPercent}%, #efe7f8 0)`,
  } satisfies CSSProperties;

  return (
    <>
      <div className="overview-metrics">
        <MetricCard label="Registered companies" value={number(companies.length)} note="Companies in your workspace" Icon={Building2} tone="violet" />
        <MetricCard label="Credits in company pools" value={number(total)} note="Available for company admins to assign" Icon={Coins} tone="mint" />
        <MetricCard label="Below 100 credits" value={number(low)} note="Company pools to review" Icon={CircleAlert} tone="amber" />
        <MetricCard label="Empty pools" value={number(zero)} note="Companies with no pool credits" Icon={Wallet} tone="rose" />
      </div>
      <div className="overview-panels">
        <section className="overview-panel">
          <PanelHeading title="Pools to review" note="Lowest balances first · progress toward 100 credits" />
          {lowest.length ? (
            <div className="overview-pool-list">
              {lowest.map((company) => (
                <div className="overview-pool-row" key={company.id}>
                  <div className="overview-row-top">
                    <span className="overview-row-name">{company.name}</span>
                    <strong>{number(company.credit_pool)} credits</strong>
                  </div>
                  <div className="overview-track" aria-hidden="true">
                    <span style={{ width: `${Math.min(100, Math.max(0, company.credit_pool))}%` }} />
                  </div>
                </div>
              ))}
            </div>
          ) : <EmptyState>{companies.length ? "Every company pool has at least 100 credits." : "No companies are registered yet."}</EmptyState>}
        </section>
        <section className="overview-panel overview-health-panel">
          <PanelHeading title="Pool coverage" note="Companies with at least 100 credits in their pool" />
          <div className="overview-ring" style={ringStyle} role="img" aria-label={`${healthyPercent}% of companies have at least 100 pool credits`}>
            <div className="overview-ring-center">
              <strong>{healthyPercent}%</strong>
              <span>covered</span>
            </div>
          </div>
          <p className="overview-panel-footnote">{number(companies.length - low)} of {number(companies.length)} companies meet the 100 credit reference.</p>
          <Link className="overview-text-link" to="/companies">Manage company pools <ArrowUpRight size={16} /></Link>
        </section>
      </div>
    </>
  );
}

function AdminInsights({ pools, employees, policies }: AdminData) {
  const people = employees.filter((employee) => employee.role === "employee");
  const empty = people.filter((employee) => employee.credit_balance === 0).length;
  const pool = pools[0]?.credit_pool ?? 0;
  const employeeCredits = people.reduce((sum, employee) => sum + employee.credit_balance, 0);
  const totalAvailable = pool + employeeCredits;
  const poolShare = totalAvailable ? (pool / totalAvailable) * 100 : 0;
  const lowest = [...people]
    .sort((a, b) => a.credit_balance - b.credit_balance)
    .slice(0, 4);

  return (
    <>
      <div className="overview-metrics">
        <MetricCard label="Company pool" value={number(pool)} note="Credits available to assign" Icon={Wallet} tone="violet" />
        <MetricCard label="Employee accounts" value={number(people.length)} note="Registered in your company" Icon={UsersRound} tone="mint" />
        <MetricCard label="No employee credits" value={number(empty)} note="Employees who may need an allocation" Icon={CircleAlert} tone="amber" />
        <MetricCard label="Active policies" value={number(activePolicies(policies))} note="Available for policy questions" Icon={BookOpenText} tone="rose" />
      </div>
      <div className="overview-panels">
        <section className="overview-panel">
          <PanelHeading title="Available credit distribution" note="Current company pool and employee balances" />
          <div className="overview-distribution-total">{number(totalAvailable)} <span>credits available in total</span></div>
          <div className="overview-distribution-track" role="img" aria-label={`${number(pool)} credits in the company pool and ${number(employeeCredits)} in employee accounts`}>
            <span className="overview-distribution-pool" style={{ width: `${poolShare}%` }} />
            <span className="overview-distribution-people" style={{ width: `${totalAvailable ? 100 - poolShare : 0}%` }} />
          </div>
          <div className="overview-legend">
            <span><i className="overview-legend-pool" />Company pool <strong>{number(pool)}</strong></span>
            <span><i className="overview-legend-people" />Employee balances <strong>{number(employeeCredits)}</strong></span>
          </div>
          <Link className="overview-text-link" to="/credits">Assign credits <ArrowUpRight size={16} /></Link>
        </section>
        <section className="overview-panel">
          <PanelHeading title="Employees to review" note="Lowest credit balances in your company" />
          {lowest.length ? (
            <ul className="overview-people-list">
              {lowest.map((employee) => (
                <li key={employee.id}>
                  <span className="overview-person-avatar" aria-hidden="true">{employee.name.slice(0, 1).toUpperCase()}</span>
                  <span className="overview-person-name">{employee.name}</span>
                  <strong className={employee.credit_balance === 0 ? "overview-zero-badge" : ""}>{number(employee.credit_balance)} credits</strong>
                </li>
              ))}
            </ul>
          ) : <EmptyState>No employees are registered yet.</EmptyState>}
        </section>
      </div>
    </>
  );
}

function EmployeeInsights({ balance, prices }: EmployeeData) {
  const available = balance.balance;
  const standardPrice = prices.Standard;
  const searches = Number.isInteger(standardPrice) && standardPrice > 0
    ? Math.floor(available / standardPrice)
    : null;
  return (
    <>
      <div className="overview-metrics overview-metrics-three">
        <MetricCard label="My credit balance" value={number(available)} note="Available for eligible actions" Icon={Wallet} tone="violet" />
        <MetricCard label="Standard searches" value={searches === null ? "—" : number(searches)} note="At the current Standard price" Icon={Sparkles} tone="mint" />
        <MetricCard label="Standard search price" value={searches === null ? "—" : number(standardPrice)} note="Credits per Standard policy search" Icon={Coins} tone="amber" />
      </div>
      <div className="overview-panels">
        <section className="overview-panel overview-runway-panel">
          <PanelHeading title="Ready for your next question?" note="Your balance compared with one Standard policy search" />
          <div className="overview-runway-icon" aria-hidden="true"><Sparkles size={28} /></div>
          <strong>{searches === null ? "Price unavailable" : searches > 0 ? "You're ready to ask" : "Credits needed"}</strong>
          <p>{searches === null
            ? "The current Standard price could not be loaded."
            : searches > 0
              ? `Your balance covers ${number(searches)} Standard ${searches === 1 ? "search" : "searches"} at ${number(standardPrice)} credits each.`
              : `A Standard policy search currently costs ${number(standardPrice)} credits.`}</p>
          <Link className="overview-text-link" to="/chat">Open policy assistant <ArrowUpRight size={16} /></Link>
        </section>
        <section className="overview-panel overview-runway-panel">
          <PanelHeading title="Need more credits?" note="Your company admin can assign credits to your account." />
          <Link className="overview-text-link" to="/credits">View my credits <ArrowUpRight size={16} /></Link>
        </section>
      </div>
    </>
  );
}

const heroCopy: Record<Role, { title: string; description: string; action: string; actionPath: string }> = {
  product_owner: {
    title: "A clearer view of every company.",
    description: "See where company pools stand and spot the ones that may need credits.",
    action: "Manage companies",
    actionPath: "/companies",
  },
  credit_manager: {
    title: "Keep your company ready.",
    description: "Follow your pool, employee balances, and policies in one place.",
    action: "Manage credits",
    actionPath: "/credits",
  },
  employee: {
    title: "Your workspace, made simple.",
    description: "Check your balance and see how many policy searches it can cover.",
    action: "View my credits",
    actionPath: "/credits",
  },
};

export function OverviewPage() {
  const { auth } = useAuth();
  const role = auth?.role;
  const scope = `${role}|${auth?.companyId || ""}|${auth?.employeeId || ""}`;
  const [loaded, setLoaded] = useState<{ scope: string; data: OverviewData } | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<ApiError | null>(null);
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    if (!role) return;
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    void loadOverview(role, controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) setLoaded({ scope, data });
      })
      .catch((failure) => {
        if (!controller.signal.aborted)
          setError(failure instanceof ApiError ? failure : new ApiError(0, "Insights could not be loaded."));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [role, scope, refresh]);

  if (!role) return null;
  const data = loaded?.scope === scope ? loaded.data : null;
  const hero = heroCopy[role];
  return (
    <div className="overview-page">
      <header className="overview-hero">
        <div className="overview-hero-content">
          <p className="overview-hero-eyebrow"><Sparkles size={16} /> Your insights</p>
          <h1>{hero.title}</h1>
          <p className="overview-hero-description">{hero.description}</p>
          <div className="overview-hero-actions">
            <Link className="overview-hero-primary" to={hero.actionPath}>{hero.action} <ArrowUpRight size={17} /></Link>
            <Link className="overview-hero-secondary" to="/chat">Ask the assistant</Link>
          </div>
        </div>
        <div className="overview-hero-visual" aria-hidden="true">
          <span className="overview-hero-orbit overview-orbit-one" />
          <span className="overview-hero-orbit overview-orbit-two" />
          <span className="overview-hero-visual-icon"><Activity size={46} strokeWidth={1.25} /></span>
        </div>
      </header>

      <div className="overview-section-heading">
        <div>
          <p className="eyebrow">Workspace overview</p>
          <h2>Insights at a glance</h2>
          <p>Based on the information your role can access.</p>
        </div>
        <button className="overview-refresh" type="button" onClick={() => setRefresh((value) => value + 1)} disabled={loading}>
          <RefreshCw size={17} /> Refresh
        </button>
      </div>
      {error && <ErrorNotice error={error} retry={() => setRefresh((value) => value + 1)} />}
      {loading && !data ? <Spinner label="Loading insights…" /> : null}
      {data?.role === "product_owner" && <OwnerInsights {...data} />}
      {data?.role === "credit_manager" && <AdminInsights {...data} />}
      {data?.role === "employee" && <EmployeeInsights {...data} />}
    </div>
  );
}
