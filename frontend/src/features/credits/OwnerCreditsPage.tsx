import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { apiRequest, ApiError } from "../../lib/api";
import type { CreditLedgerEntry } from "../../lib/types";
import { ErrorNotice } from "../../components/ErrorNotice";
import { Spinner } from "../../components/Spinner";
import { Table } from "../../components/Table";
import { EmptyState } from "../../components/EmptyState";

export function OwnerCreditsPage() {
  const [entries, setEntries] = useState<CreditLedgerEntry[] | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [filters, setFilters] = useState("");

  useEffect(() => {
    let current = true;
    setEntries(null);
    setError(null);
    void apiRequest<CreditLedgerEntry[]>(`/credits/ledger${filters}`)
      .then((rows) => {
        if (current) setEntries(rows);
      })
      .catch((failure) => {
        if (current)
          setError(
            failure instanceof ApiError
              ? failure
              : new ApiError(0, "Credit history could not be loaded."),
          );
      });
    return () => {
      current = false;
    };
  }, [filters]);

  function applyFilters(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const query = new URLSearchParams();
    for (const key of ["company_id", "user_id", "date_from", "date_to"]) {
      const value = String(fields.get(key) || "").trim();
      if (value) query.set(key, value);
    }
    setFilters(query.size ? `?${query}` : "");
  }

  return (
    <div className="mx-auto max-w-6xl">
      <p className="eyebrow">Credits</p>
      <h1 className="page-heading">Credit history</h1>
      <p className="mb-5 text-ink-muted">
        Review allocation and consumption records.{" "}
        <Link to="/companies" className="underline">
          Manage company credits
        </Link>
      </p>
      <form
        className="mb-5 flex flex-wrap items-end gap-3"
        onSubmit={applyFilters}
      >
        {(
          [
            ["company_id", "Company ID"],
            ["user_id", "User ID"],
            ["date_from", "From"],
            ["date_to", "To"],
          ] as const
        ).map(([name, label]) => (
          <label key={name} className="text-sm">
            {label}
            <input
              className="app-field mt-1"
              name={name}
              type={name.startsWith("date_") ? "date" : "text"}
              maxLength={200}
            />
          </label>
        ))}
        <button className="app-button" type="submit">
          Filter
        </button>
      </form>
      {error && <ErrorNotice error={error} />}
      {!error && entries === null && (
        <Spinner label="Loading credit history…" />
      )}
      {entries &&
        (entries.length ? (
          <Table
            headings={[
              "Time",
              "Type",
              "Company",
              "User",
              "Amount",
              "Balance after",
            ]}
          >
            {entries.map((entry) => (
              <tr key={entry.id}>
                <td>{entry.time}</td>
                <td>{entry.type}</td>
                <td>{entry.company_id}</td>
                <td>{entry.user_id}</td>
                <td>{entry.amount}</td>
                <td>{entry.balance_after}</td>
              </tr>
            ))}
          </Table>
        ) : (
          <EmptyState>No credit moves match these filters.</EmptyState>
        ))}
    </div>
  );
}
