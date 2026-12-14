import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
} from "react";
import { Button } from "../../components/Button";
import { Card } from "../../components/Card";
import { EmptyState } from "../../components/EmptyState";
import { ErrorNotice } from "../../components/ErrorNotice";
import { FormField } from "../../components/FormField";
import { Spinner } from "../../components/Spinner";
import { Table } from "../../components/Table";
import { apiRequest, ApiError } from "../../lib/api";
import type {
  CompanyPool,
  GiveCompanyCreditsRequest,
  RegisterCompanyRequest,
} from "../../lib/types";
import { positiveWholeNumber } from "../../lib/validation";

export function CompaniesPage() {
  const [companies, setCompanies] = useState<CompanyPool[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<ApiError | null>(null);
  const [actionError, setActionError] = useState<ApiError | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const pendingAllocations = useRef(
    new Map<string, { amount: number; key: string }>(),
  );

  const reload = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      setCompanies(await apiRequest<CompanyPool[]>("/admin/companies"));
    } catch (failure) {
      setLoadError(
        failure instanceof ApiError
          ? failure
          : new ApiError(0, "Companies could not be loaded."),
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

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
      await apiRequest<CompanyPool>("/admin/companies", {
        method: "POST",
        body: { name } satisfies RegisterCompanyRequest,
      });
      form.reset();
      setNotice("Company registered.");
      await reload();
    } catch (failure) {
      setActionError(
        failure instanceof ApiError
          ? failure
          : new ApiError(0, "The company could not be registered."),
      );
    } finally {
      setBusy(false);
    }
  }

  async function giveCredits(
    event: FormEvent<HTMLFormElement>,
    companyId: string,
  ) {
    event.preventDefault();
    const form = event.currentTarget;
    const amount = positiveWholeNumber(
      String(new FormData(form).get("amount") || ""),
    );
    if (!companyId.trim() || amount === null) {
      setActionError(
        new ApiError(422, "Please check the form values and try again."),
      );
      return;
    }
    setBusy(true);
    setActionError(null);
    setNotice(null);
    const prior = pendingAllocations.current.get(companyId);
    const key = prior?.amount === amount ? prior.key : crypto.randomUUID();
    pendingAllocations.current.set(companyId, { amount, key });
    try {
      await apiRequest<unknown>(
        `/admin/companies/${encodeURIComponent(companyId)}/credits`,
        {
          method: "POST",
          body: { amount } satisfies GiveCompanyCreditsRequest,
          idempotencyKey: key,
        },
      );
      pendingAllocations.current.delete(companyId);
      form.reset();
      setNotice("Credits added to the company pool.");
      await reload();
    } catch (failure) {
      if (
        failure instanceof ApiError &&
        failure.status >= 400 &&
        failure.status < 500
      )
        pendingAllocations.current.delete(companyId);
      setActionError(
        failure instanceof ApiError
          ? failure
          : new ApiError(0, "Credits could not be added."),
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mx-auto max-w-6xl">
      <p className="eyebrow">Product owner</p>
      <h1 className="page-heading">Companies</h1>
      {notice && (
        <div className="app-alert-success mb-5" role="status">
          {notice}
        </div>
      )}
      {actionError && <ErrorNotice error={actionError} />}
      {loadError && (
        <ErrorNotice error={loadError} retry={() => void reload()} />
      )}
      <div className="grid gap-5 lg:grid-cols-2">
        <Card>
          <h2 className="mb-5 text-lg font-semibold">Register company</h2>
          <form className="space-y-4" onSubmit={register}>
            <FormField
              id="company-name"
              name="name"
              label="Company name"
              maxLength={200}
              required
            />
            <Button disabled={busy}>Register</Button>
          </form>
        </Card>
        <Card className="lg:col-span-2">
          <h2 className="mb-5 text-lg font-semibold">Company pools</h2>
          {loading && !companies ? (
            <Spinner label="Loading companies…" />
          ) : companies?.length ? (
            <Table headings={["Company", "ID", "Pool", "Add credits"]}>
              {companies.map((company, index) => (
                <tr key={company.id}>
                  <td>{company.name}</td>
                  <td>
                    <code>{company.id}</code>
                  </td>
                  <td>{company.credit_pool}</td>
                  <td>
                    <form
                      className="flex min-w-48 items-end gap-2"
                      onSubmit={(event) => void giveCredits(event, company.id)}
                    >
                      <div>
                        <label
                          className="app-label"
                          htmlFor={`amount-${index}`}
                        >
                          Credit amount for {company.name}
                        </label>
                        <input
                          className="app-field"
                          id={`amount-${index}`}
                          name="amount"
                          type="number"
                          min={1}
                          step={1}
                          required
                        />
                      </div>
                      <Button disabled={busy}>Add</Button>
                    </form>
                  </td>
                </tr>
              ))}
            </Table>
          ) : companies ? (
            <EmptyState>No companies are available.</EmptyState>
          ) : null}
        </Card>
      </div>
    </div>
  );
}
