import { useRef, useState, type FormEvent } from "react";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { ErrorNotice } from "../../components/ErrorNotice";
import { FormField } from "../../components/FormField";
import { Spinner } from "../../components/Spinner";
import { apiRequest, ApiError } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { Link } from "react-router-dom";
import { Activity, ChartPie, Coins } from "lucide-react";
import type { AssignCreditsRequest } from "../../lib/types";
import { positiveWholeNumber } from "../../lib/validation";
import { useCredits } from "./useCredits";
import { CREDIT_BALANCE_CHANGED, CreditIndicator } from "./CreditIndicator";
import { CreditInsightsCard } from "./CreditInsightsCard";
import { LowCreditBanner } from "../usage/CompanyUsagePage";

export function CreditsPage() {
  const { auth } = useAuth();
  const role = auth?.role ?? "employee";
  const { data, loading, error, reload } = useCredits(role);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const [activeSection, setActiveSection] = useState<"insights" | "breakdown" | "assign" | "return">("insights");
  const pendingReturns = useRef(new Map<string, { amount: number; key: string }>());

  async function assign(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const employee_id = String(fields.get("employee_id") || "").trim();
    const amount = positiveWholeNumber(String(fields.get("amount") || ""));
    if (!employee_id || amount === null) {
      setActionError(
        new ApiError(422, "Please check the form values and try again."),
      );
      return;
    }
    setBusy(true);
    setActionError(null);
    setNotice(null);
    try {
      await apiRequest<unknown>("/credits/assign", {
        method: "POST",
        body: { employee_id, amount } satisfies AssignCreditsRequest,
      });
      form.reset();
      setNotice("Credits assigned to the employee.");
      await reload();
      window.dispatchEvent(new Event(CREDIT_BALANCE_CHANGED));
    } catch (failure) {
      setActionError(
        failure instanceof ApiError
          ? failure
          : new ApiError(
              0,
              "The service could not complete the request. Please try again.",
            ),
      );
    } finally {
      setBusy(false);
    }
  }

  async function returnCredits(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const employee_id = String(fields.get("employee_id") || "").trim();
    const amount = positiveWholeNumber(String(fields.get("amount") || ""));
    if (!employee_id || amount === null) {
      setActionError(new ApiError(422, "Choose an employee and a positive credit amount."));
      return;
    }
    setBusy(true);
    setActionError(null);
    setNotice(null);
    const prior = pendingReturns.current.get(employee_id);
    const key = prior?.amount === amount ? prior.key : crypto.randomUUID();
    pendingReturns.current.set(employee_id, { amount, key });
    try {
      await apiRequest("/credits/return", { method: "POST", body: { employee_id, amount }, idempotencyKey: key });
      pendingReturns.current.delete(employee_id);
      form.reset();
      setNotice(`${amount} credits returned to the company pool.`);
      await reload();
      window.dispatchEvent(new Event(CREDIT_BALANCE_CHANGED));
    } catch (failure) {
      if (failure instanceof ApiError && failure.status >= 400 && failure.status < 500)
        pendingReturns.current.delete(employee_id);
      setActionError(failure instanceof ApiError ? failure : new ApiError(0, "Credits could not be returned."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mx-auto max-w-6xl">
      <p className="eyebrow">Credits</p>
      <h1 className="page-heading">{role === "product_owner" ? "Manage Credits" : "My Credits"}</h1>
      {role === "credit_manager" && <nav aria-label="My Credits sections" className="mb-6 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        {([
          { key: "insights", label: "Credit insights", Icon: Activity, color: "border-indigo-200 bg-indigo-50 text-indigo-800" },
          { key: "breakdown", label: "Company credit breakdown", Icon: ChartPie, color: "border-violet-200 bg-violet-50 text-violet-800" },
          { key: "assign", label: "Assign credits", Icon: Coins, color: "border-emerald-200 bg-emerald-50 text-emerald-800" },
          { key: "return", label: "Return credits", Icon: Coins, color: "border-cyan-200 bg-cyan-50 text-cyan-800" },
        ] as const).map(({ key, label, Icon, color }) => <button key={key} type="button" aria-pressed={activeSection === key} onClick={() => setActiveSection(key)}
          className={`flex min-h-16 items-center gap-2 rounded-2xl border px-3 py-3 text-left text-sm font-semibold shadow-sm transition hover:-translate-y-0.5 hover:shadow-md focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 ${color} ${activeSection === key ? "ring-2 ring-indigo-500 ring-offset-2" : ""}`}>
          <Icon size={20} className="shrink-0" aria-hidden="true" /><span>{label}</span>
        </button>)}
      </nav>}
      {role === "credit_manager" && <LowCreditBanner />}
      {role === "employee" && <Card className="mb-5 flex items-center justify-between gap-5 border-teal-200 bg-teal-50/70">
        <div>
          <h2 className="text-xl font-semibold">Your current credits</h2>
          <p className="mt-1 text-sm text-ink-muted">Credits available for your AI Assistant actions.</p>
        </div>
        <CreditIndicator />
      </Card>}
      {role === "product_owner" && <Link to="/credits" className="app-button mb-5">View credit history</Link>}
      {(role !== "credit_manager" || activeSection === "insights" || activeSection === "breakdown") &&
        <CreditInsightsCard role={role} section={role === "credit_manager" ? activeSection as "insights" | "breakdown" : "all"} />}
      {notice && (
        <div className="app-alert-success mb-5" role="status">
          {notice}
        </div>
      )}
      {actionError && <ErrorNotice error={actionError} />}
      {error && <ErrorNotice error={error} retry={() => void reload()} />}
      {loading && !data ? (
        <Spinner label="Loading credits…" />
      ) : (
        data && (
          <>
            {role === "credit_manager" && (activeSection === "assign" || activeSection === "return") && (
              <div className="mb-6 grid gap-5">
                {activeSection === "assign" &&
                <Card className="border-emerald-200 bg-emerald-50/70">
                  <h2 className="mb-5 text-lg font-semibold">Assign credits</h2>
                  <form className="space-y-4" onSubmit={assign}>
                    <div>
                      <label className="app-label" htmlFor="employee">
                        Employee
                      </label>
                      <select
                        id="employee"
                        name="employee_id"
                        className="app-field"
                        required
                        defaultValue=""
                      >
                        <option value="">Choose an employee</option>
                        {data.employees
                          ?.filter((employee) => employee.role === "employee" && employee.active !== false)
                          .map((employee) => (
                            <option key={employee.id} value={employee.id}>
                              {employee.name} · {employee.credit_balance}{" "}
                              credits
                            </option>
                          ))}
                      </select>
                      {!data.employees?.some(
                        (employee) => employee.role === "employee" && employee.active !== false,
                      ) && (
                        <p className="mt-2 text-sm text-ink-muted">
                          Register an employee first to assign credits.
                        </p>
                      )}
                    </div>
                    <FormField
                      id="amount"
                      name="amount"
                      label="Amount"
                      type="number"
                      min={1}
                      step={1}
                      required
                    />
                    <Button disabled={busy}>Assign</Button>
                  </form>
                </Card>}
                {activeSection === "return" && <Card className="border-cyan-200 bg-cyan-50/70">
                  <h2 className="mb-2 text-lg font-semibold">Return employee credits</h2>
                  <p className="mb-5 text-sm text-ink-muted">Move unused credits back to the company pool. Employee records and credit history stay in place.</p>
                  <form className="space-y-4" onSubmit={returnCredits}>
                    <label className="app-label" htmlFor="return-employee">Employee</label>
                    <select id="return-employee" name="employee_id" className="app-field" required defaultValue="">
                      <option value="">Choose an employee</option>
                      {data.employees?.filter((person) => person.role === "employee" && person.credit_balance > 0).map((person) =>
                        <option key={person.id} value={person.id}>{person.name} - {person.credit_balance} available{person.active === false ? " (AI access inactive)" : ""}</option>)}
                    </select>
                    <FormField id="return-amount" name="amount" label="Credits to return" type="number" min={1} step={1} required />
                    <Button disabled={busy}>Return to company pool</Button>
                  </form>
                </Card>}
              </div>
            )}
          </>
        )
      )}
    </div>
  );
}
