import { useState } from "react";
import { ArrowLeft, ArrowRight, Coins, FileText, Sparkles } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { Card } from "../../components/Card";
import { useAuth, type AuthContext } from "../../lib/auth";
import {
  ApiError,
  developmentChoices,
  verifyManualIdentity,
} from "../../lib/api";
import { roleLabels, type Role } from "../../lib/roles";
import type { DevelopmentCompany, DevelopmentEmployee } from "../../lib/types";

const roles = [
  {
    id: "employee",
    description: "View your credits and ask about company policies.",
    Icon: Sparkles,
  },
  {
    id: "credit_manager",
    description: "Manage employee credits and policy versions.",
    Icon: Coins,
  },
  {
    id: "product_owner",
    description: "Manage company credits and policies.",
    Icon: FileText,
  },
] as const;

function companyList(value: unknown): DevelopmentCompany[] {
  if (!Array.isArray(value)) throw new Error("Invalid company list");
  return value.filter(
    (item): item is DevelopmentCompany =>
      item && typeof item.id === "string" && typeof item.name === "string",
  );
}

function employeeList(value: unknown): DevelopmentEmployee[] {
  if (!Array.isArray(value)) throw new Error("Invalid employee list");
  return value.filter(
    (item): item is DevelopmentEmployee =>
      item &&
      typeof item.id === "string" &&
      typeof item.name === "string" &&
      typeof item.company_id === "string",
  );
}

export function RoleSelectionPage() {
  const { selectIdentity } = useAuth();
  const navigate = useNavigate();
  const [step, setStep] = useState<"role" | "company" | "employee">("role");
  const [role, setRole] = useState<Role | null>(null);
  const [companies, setCompanies] = useState<DevelopmentCompany[]>([]);
  const [employees, setEmployees] = useState<DevelopmentEmployee[]>([]);
  const [companyId, setCompanyId] = useState("");
  const [employeeId, setEmployeeId] = useState("");
  const [busy, setBusy] = useState<Role | null>(null);
  const [activeRole, setActiveRole] = useState<Role | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function finish(
    selectedRole: Role,
    selectedCompany = "",
    selectedEmployee = "",
  ) {
    if (selectedRole === "employee" && selectedCompany && !selectedEmployee) {
      setError("Choose a registered employee for this company.");
      return;
    }
    setBusy(selectedRole);
    setError(null);
    const selection: AuthContext = {
      role: selectedRole,
      selectedCompanyId: selectedCompany || undefined,
      selectedEmployeeId: selectedEmployee || undefined,
    };
    try {
      const identity = await verifyManualIdentity(selection);
      if (
        identity.role !== selectedRole ||
        !identity.company_id ||
        !identity.user_id ||
        (selectedCompany && identity.company_id !== selectedCompany) ||
        (selectedEmployee && identity.user_id !== selectedEmployee)
      )
        throw new ApiError(401, "The development token was refused.");
      selectIdentity({
        ...selection,
        companyId: identity.company_id,
        companyName:
          companies.find((company) => company.id === identity.company_id)
            ?.name || identity.company_id,
        employeeId: selectedRole === "employee" ? identity.user_id : undefined,
        employeeName:
          selectedRole === "employee"
            ? employees.find((employee) => employee.id === identity.user_id)
                ?.name || identity.user_id
            : undefined,
      });
      navigate("/chat");
    } catch (failure) {
      setError(
        failure instanceof ApiError
          ? failure.status === 401 || failure.status === 403
            ? "The development token was refused."
            : failure.message
          : "The service could not complete the request. Please try again.",
      );
    } finally {
      setBusy(null);
    }
  }

  async function choose(selectedRole: Role) {
    setBusy(selectedRole);
    setActiveRole(selectedRole);
    setError(null);
    const cardAnimation = new Promise<void>((resolve) =>
      window.setTimeout(resolve, 360),
    );
    if (selectedRole === "product_owner") {
      await cardAnimation;
      await finish(selectedRole);
      setActiveRole(null);
      return;
    }
    try {
      const companyResponse =
        await developmentChoices<unknown>("/dev/companies");
      const employeeResponse =
        selectedRole === "employee"
          ? await developmentChoices<unknown>("/dev/employees")
          : [];
      setCompanies(companyList(companyResponse));
      setEmployees(employeeList(employeeResponse));
      await cardAnimation;
      setRole(selectedRole);
      setCompanyId("");
      setEmployeeId("");
      setStep("company");
    } catch (failure) {
      await cardAnimation;
      setError(
        failure instanceof ApiError && failure.status === 404
          ? "Development company and employee choices are unavailable from this backend."
          : failure instanceof ApiError
            ? failure.message
            : "The service could not complete the request. Please try again.",
      );
    } finally {
      setBusy(null);
      setActiveRole(null);
    }
  }

  function continueCompany() {
    setError(null);
    if (role === "credit_manager") void finish(role, companyId);
    else {
      setEmployeeId("");
      setStep("employee");
    }
  }

  return (
    <main className="role-selection mx-auto flex min-h-screen max-w-5xl flex-col justify-center px-5 py-16">
      <p className="eyebrow">HCM AI Assistant</p>
      <p className="mb-3 text-sm text-accent">
        {step === "role"
          ? "Step 1 of up to 3"
          : step === "company"
            ? `Step 2 of ${role === "employee" ? 3 : 2}`
            : "Step 3 of 3"}
      </p>
      <h1 className="mb-3 text-3xl font-semibold">
        {step === "role"
          ? "Select role"
          : step === "company"
            ? "Select company"
            : "Select employee"}
      </h1>
      {step === "role" && (
        <p className="mb-8 max-w-xl text-ink-muted">
          Choose a development role to explore the assistant.
        </p>
      )}
      {error && (
        <div className="app-alert-error mb-5" role="alert">
          {error}
        </div>
      )}
      {step === "role" && (
        <div className="grid gap-5 md:grid-cols-3">
          {roles.map(({ id, description, Icon }, index) => (
            <Card
              key={id}
              className={`role-choice-card !p-0 ${activeRole === id ? "role-choice-selected" : ""}`}
            >
              <button
                type="button"
                disabled={busy !== null}
                aria-label={`${roleLabels[id]} role`}
                aria-describedby={`role-desc-${id}`}
                className="role-choice-button flex h-full w-full flex-col items-start rounded-2xl p-6 text-left"
                onClick={() => void choose(id)}
              >
                <span className="mb-7 flex w-full items-start justify-between">
                  <span className="role-choice-icon">
                    <Icon size={25} strokeWidth={1.75} aria-hidden="true" />
                  </span>
                  <span className="role-choice-number">0{index + 1}</span>
                </span>
                <span className="mb-2 text-lg font-semibold">
                  {roleLabels[id]}
                </span>
                <span id={`role-desc-${id}`} className="min-h-14 text-sm text-ink-muted">
                  {description}
                </span>
                <span className="role-choice-action mt-6 flex items-center gap-2 text-sm font-semibold text-accent">
                  {busy === id ? "Checking role…" : "Continue"}{" "}
                  <ArrowRight size={17} />
                </span>
              </button>
            </Card>
          ))}
        </div>
      )}
      {step === "company" && (
        <Card className="max-w-xl">
          <label className="app-label" htmlFor="company_id">
            Company
          </label>
          <select
            className="app-field"
            id="company_id"
            value={companyId}
            onChange={(event) => setCompanyId(event.target.value)}
          >
            <option value="">Default company</option>
            {companies.map((company) => (
              <option key={company.id} value={company.id}>
                {company.name}
              </option>
            ))}
          </select>
          <p className="mt-3 text-sm text-ink-muted">
            Choose a company for an Admin Company or a registered employee.
            Leave it blank for product-owner or the default demo employee.
          </p>
          <div className="mt-8 flex gap-3">
            <button
              className="app-button app-button-secondary"
              type="button"
              disabled={busy !== null}
              onClick={() => {
                setError(null);
                setStep("role");
              }}
            >
              <ArrowLeft size={17} /> Back
            </button>
            <button
              className="app-button"
              type="button"
              disabled={busy !== null}
              onClick={continueCompany}
            >
              {busy ? "Checking role…" : "Continue"} <ArrowRight size={17} />
            </button>
          </div>
        </Card>
      )}
      {step === "employee" && (
        <Card className="max-w-xl">
          <label className="app-label" htmlFor="employee_id">
            Registered employee
          </label>
          <select
            className="app-field"
            id="employee_id"
            value={employeeId}
            onChange={(event) => setEmployeeId(event.target.value)}
          >
            <option value="">None</option>
            {companies
              .filter((company) => !companyId || company.id === companyId)
              .map((company) => (
                <optgroup key={company.id} label={company.name}>
                  {employees
                    .filter((employee) => employee.company_id === company.id)
                    .map((employee) => (
                      <option key={employee.id} value={employee.id}>
                        {employee.name}{employee.active === false ? ` (AI deactivated, ${employee.credit_balance ?? 0} credits)` : ""}
                      </option>
                    ))}
                </optgroup>
              ))}
          </select>
          <p className="mt-3 text-sm text-ink-muted">
            With the employee token, choose the employee who should sign in.
          </p>
          <div className="mt-8 flex gap-3">
            <button
              className="app-button app-button-secondary"
              type="button"
              disabled={busy !== null}
              onClick={() => {
                setError(null);
                setStep("company");
              }}
            >
              <ArrowLeft size={17} /> Back
            </button>
            <button
              className="app-button"
              type="button"
              disabled={busy !== null}
              onClick={() => void finish("employee", companyId, employeeId)}
            >
              {busy ? "Checking role…" : "Continue"} <ArrowRight size={17} />
            </button>
          </div>
        </Card>
      )}
    </main>
  );
}
