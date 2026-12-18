import {
  useCallback,
  useEffect,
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
  RegisterCompanyRequest,
} from "../../lib/types";

export function CompaniesPage() {
  const [companies, setCompanies] = useState<CompanyPool[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<ApiError | null>(null);
  const [actionError, setActionError] = useState<ApiError | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [companySearch, setCompanySearch] = useState("");
  const [section, setSection] = useState<"manage" | "search">("manage");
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

  return (
    <div className="mx-auto max-w-6xl">
      <p className="eyebrow">Product owner</p>
      <h1 className="page-heading">Companies</h1>
      <nav aria-label="Companies sections" className="mb-6 grid gap-2 sm:grid-cols-2">
        {([ ["manage", "Register company"], ["search", "Search company"] ] as const).map(([key, label]) =>
          <button key={key} type="button" aria-pressed={section === key} onClick={() => setSection(key)}
            className={`min-h-16 rounded-2xl border px-4 py-3 text-left text-sm font-semibold shadow-sm transition hover:shadow-md ${key === "search" ? "border-sky-200 bg-sky-50 text-sky-900" : "border-indigo-200 bg-indigo-50 text-indigo-900"} ${section === key ? "ring-2 ring-indigo-500 ring-offset-2" : ""}`}>{label}</button>)}
      </nav>
      {notice && (
        <div className="app-alert-success mb-5" role="status">
          {notice}
        </div>
      )}
      {actionError && <ErrorNotice error={actionError} />}
      {loadError && (
        <ErrorNotice error={loadError} retry={() => void reload()} />
      )}
      {section === "search" && <Card className="border-sky-200 bg-sky-50/60">
        <h2 className="mb-4 text-lg font-semibold">Search company</h2>
        <label className="mb-4 block text-sm">Find a company
          <input className="app-field mt-1" type="search" placeholder="Search by name or ID" value={companySearch} onChange={(event) => setCompanySearch(event.target.value)} />
        </label>
        {loading && !companies ? <Spinner label="Loading companies…" /> : companies?.length ?
          <Table headings={["Company", "ID", "Available company credits", "AI access"]}>
            {companies.filter((company) => `${company.name} ${company.id}`.toLowerCase().includes(companySearch.trim().toLowerCase())).map((company) =>
              <tr key={company.id}><td>{company.name}</td><td><code>{company.id}</code></td><td>{company.credit_pool}</td><td>{company.active === false ? "Inactive" : "Active"}</td></tr>)}
          </Table> : companies ? <EmptyState>No companies are available.</EmptyState> : null}
        {companies?.length && !companies.some((company) => `${company.name} ${company.id}`.toLowerCase().includes(companySearch.trim().toLowerCase())) ?
          <EmptyState>No companies match your search.</EmptyState> : null}
      </Card>}
      {section === "manage" && <div className="max-w-2xl">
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

      </div>}
    </div>
  );
}
