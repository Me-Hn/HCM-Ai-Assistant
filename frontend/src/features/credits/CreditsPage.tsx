import { useState, type FormEvent } from "react";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { EmptyState } from "../../components/EmptyState";
import { ErrorNotice } from "../../components/ErrorNotice";
import { FormField } from "../../components/FormField";
import { Spinner } from "../../components/Spinner";
import { Table } from "../../components/Table";
import { apiRequest, ApiError } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import type {
  AssignCreditsRequest,
  RegisterEmployeeRequest,
} from "../../lib/types";
import { positiveWholeNumber } from "../../lib/validation";
import { useCredits } from "./useCredits";

export function CreditsPage() {
  const { auth } = useAuth();
  const role = auth?.role === "credit_manager" ? "credit_manager" : "employee";
  const { data, loading, error, reload } = useCredits(role);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);

  async function register(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const name = String(new FormData(form).get("name") || "").trim();
    if (!name || name.length > 200) {
      setActionError(
        new ApiError(422, "Please check the form values and try again."),
      );
      return;
    }
    setBusy(true);
    setActionError(null);
    setNotice(null);
    try {
      await apiRequest<unknown>("/company/employees", {
        method: "POST",
        body: { name } satisfies RegisterEmployeeRequest,
      });
      form.reset();
      setNotice("Employee registered. You can now assign credits.");
      await reload();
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

  return (
    <div className="mx-auto max-w-6xl">
      <p className="eyebrow">Credits</p>
      <h1 className="page-heading">
        {role === "credit_manager" ? "Company credits" : "My credits"}
      </h1>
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
            <div className="mb-6 flex flex-wrap gap-4">
              {role === "credit_manager" ? (
                data.pools?.map((pool) => (
                  <Card key={pool.id} className="min-w-48">
                    <span className="block text-sm text-ink-muted">
                      Company pool
                    </span>
                    <strong className="mt-2 block text-3xl font-semibold">
                      {pool.credit_pool}
                    </strong>
                  </Card>
                ))
              ) : (
                <Card className="min-w-48">
                  <span className="block text-sm text-ink-muted">
                    My credit balance
                  </span>
                  <strong className="mt-2 block text-3xl font-semibold">
                    {data.balance?.balance ?? "—"}
                  </strong>
                </Card>
              )}
            </div>
            {role === "credit_manager" && (
              <div className="mb-6 grid gap-5 lg:grid-cols-2">
                <Card>
                  <h2 className="mb-5 text-lg font-semibold">
                    Register employee
                  </h2>
                  <form className="space-y-4" onSubmit={register}>
                    <FormField
                      id="employee-name"
                      name="name"
                      label="Employee name"
                      maxLength={200}
                      required
                    />
                    <Button disabled={busy}>Register</Button>
                  </form>
                </Card>
                <Card>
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
                          ?.filter((employee) => employee.role === "employee")
                          .map((employee) => (
                            <option key={employee.id} value={employee.id}>
                              {employee.name} · {employee.credit_balance}{" "}
                              credits
                            </option>
                          ))}
                      </select>
                      {!data.employees?.some(
                        (employee) => employee.role === "employee",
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
                </Card>
                <Card className="lg:col-span-2">
                  <h2 className="mb-5 text-lg font-semibold">Employees</h2>
                  <Table headings={["Name", "ID", "Role", "Balance"]}>
                    {data.employees?.map((employee) => (
                      <tr key={employee.id}>
                        <td>{employee.name}</td>
                        <td>
                          <code>{employee.id}</code>
                        </td>
                        <td>{employee.role}</td>
                        <td>{employee.credit_balance}</td>
                      </tr>
                    ))}
                  </Table>
                  {!data.employees?.length && (
                    <EmptyState>No employees are registered yet.</EmptyState>
                  )}
                </Card>
              </div>
            )}
            <Card>
              <h2 className="mb-5 text-lg font-semibold">
                {role === "credit_manager" ? "Company ledger" : "My ledger"}
              </h2>
              {data.ledger.length ? (
                <Table
                  headings={["Time", "Type", "User", "Amount", "Balance after"]}
                >
                  {data.ledger.map((entry) => (
                    <tr key={entry.id}>
                      <td>{entry.time}</td>
                      <td>{entry.type}</td>
                      <td>
                        <code>{entry.user_id}</code>
                      </td>
                      <td>{entry.amount}</td>
                      <td>{entry.balance_after}</td>
                    </tr>
                  ))}
                </Table>
              ) : (
                <EmptyState>No credit moves are available.</EmptyState>
              )}
            </Card>
          </>
        )
      )}
    </div>
  );
}
