import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../../lib/auth";
import { OwnerCreditsPage } from "./OwnerCreditsPage";

describe("Product Owner credit history", () => {
  it("builds company buttons from registered companies and shows selected employee credits", async () => {
    const companies = [
      { id: "company-a", name: "Company A", credit_pool: 20 },
      { id: "company-new", name: "New Company", credit_pool: 10 },
    ];
    const ledger = [
      { id: "a", time: "2026-12-15", type: "given", company_id: "company-a", user_id: "owner", amount: 20, balance_after: 20 },
      { id: "n", time: "2026-12-16", type: "assigned", company_id: "company-new", user_id: "employee-new", amount: 5, balance_after: 5 },
    ];
    vi.stubGlobal("fetch", vi.fn(async (path: string) => {
      let body: unknown;
      if (path === "/api/admin/companies") body = companies;
      else if (path.startsWith("/api/credits/ledger")) {
        const selected = new URL(path, "http://local").searchParams.get("company_id");
        body = selected ? ledger.filter((entry) => entry.company_id === selected) : ledger;
      } else if (path === "/api/usage/overview?company_id=company-new") body = {
        role: "product_owner", employees: [{ id: "employee-new", name: "New Employee", credits_given: 5, credits_used: 0, credits_left: 5 }],
      };
      else if (path === "/api/usage/overview?company_id=company-a") body = {
        role: "product_owner", employees: [{ id: "employee-a", name: "Alice", credits_given: 8, credits_used: 2, credits_left: 6 }],
      };
      else throw new Error(`Unexpected request: ${path}`);
      return { ok: true, status: 200, json: async () => body } as Response;
    }));
    render(<MemoryRouter><AuthProvider initialAuth={{ role: "product_owner" }}><OwnerCreditsPage /></AuthProvider></MemoryRouter>);
    expect(await screen.findByRole("button", { name: "New Company" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Employee credits" })).toBeInTheDocument();
    expect(await screen.findByText("Alice")).toBeInTheDocument();
    expect(screen.getByText("New Employee")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "New Company" }));
    expect(await screen.findByText("New Employee")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Credit remover" }));
    expect(screen.getByText("New Company credit moves")).toBeInTheDocument();
    await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([path]) => String(path) === "/api/credits/ledger?company_id=company-new")).toBe(true));
    fireEvent.click(screen.getByRole("button", { name: "Employee credits" }));
    expect(screen.getByRole("button", { name: "New Company" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "All companies" }));
    expect(await screen.findByText("Alice")).toBeInTheDocument();
    expect(screen.getByText("New Employee")).toBeInTheDocument();
  });

  it("deactivates a company here and refreshes its history", async () => {
    let active = true;
    vi.stubGlobal("fetch", vi.fn(async (path: string, options?: RequestInit) => {
      if (path === "/api/admin/companies/company-a/deactivate" && options?.method === "POST") {
        active = false;
        return { ok: true, status: 200, json: async () => ({ id: "company-a", name: "Company A", credit_pool: 0, active: false, returned_credits: 10 }) } as Response;
      }
      const body = path === "/api/admin/companies"
        ? [{ id: "company-a", name: "Company A", credit_pool: active ? 10 : 0, active,
             ...(active ? {} : { deactivated_at: "2026-12-17T10:00:00Z", returned_credits: 10 }) }]
        : path.startsWith("/api/credits/ledger") ? [] : null;
      if (body === null) throw new Error(`Unexpected request: ${path}`);
      return { ok: true, status: 200, json: async () => body } as Response;
    }));
    render(<MemoryRouter><AuthProvider initialAuth={{ role: "product_owner" }}><OwnerCreditsPage /></AuthProvider></MemoryRouter>);
    fireEvent.click(screen.getByRole("button", { name: "Deactivate company" }));
    expect(await screen.findByRole("heading", { name: "Deactivate company" })).toBeInTheDocument();
    fireEvent.change(screen.getByRole("combobox", { name: "Company" }), { target: { value: "company-a" } });
    fireEvent.click(screen.getByRole("button", { name: "Review deactivation" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm deactivation" }));
    expect(await screen.findByRole("status")).toHaveTextContent("10 unused credits returned");
    fireEvent.click(screen.getByRole("button", { name: "Deactivate company history" }));
    await waitFor(() => expect(within(screen.getByRole("table")).getByText("10")).toBeInTheDocument());
    expect(within(screen.getByRole("table")).getByText("0")).toBeInTheDocument();
    expect(vi.mocked(fetch).mock.calls.some(([path]) => String(path) === "/api/admin/companies/company-a/deactivate")).toBe(true);
  });

  it("activates a deactivated company without restoring its credits", async () => {
    let active = false;
    vi.stubGlobal("fetch", vi.fn(async (path: string, options?: RequestInit) => {
      if (path === "/api/admin/companies/company-a/activate" && options?.method === "POST") {
        active = true;
        return { ok: true, status: 200, json: async () => ({ id: "company-a", name: "Company A", credit_pool: 0, active: true }) } as Response;
      }
      const body = path === "/api/admin/companies"
        ? [{ id: "company-a", name: "Company A", credit_pool: 0, active, deactivated_at: "2026-12-17T10:00:00Z", returned_credits: 10 }]
        : path.startsWith("/api/credits/ledger") ? [] : null;
      if (body === null) throw new Error(`Unexpected request: ${path}`);
      return { ok: true, status: 200, json: async () => body } as Response;
    }));
    render(<MemoryRouter><AuthProvider initialAuth={{ role: "product_owner" }}><OwnerCreditsPage /></AuthProvider></MemoryRouter>);
    fireEvent.click(within(screen.getByRole("navigation", { name: "Credit History sections" })).getByRole("button", { name: "Activate company" }));
    await screen.findByRole("option", { name: "Company A" });
    fireEvent.change(screen.getByRole("combobox", { name: "Deactivated company" }), { target: { value: "company-a" } });
    expect(screen.getAllByRole("button", { name: "Activate company" })[1]).toBeEnabled();
    fireEvent.click(screen.getAllByRole("button", { name: "Activate company" })[1]);
    expect(await screen.findByRole("status")).toHaveTextContent("credit balance remains zero");
    await waitFor(() => expect(screen.queryByRole("option", { name: "Company A" })).not.toBeInTheDocument());
    expect(active).toBe(true);
  });

  it("returns credits through Credit remover and refreshes the company pool", async () => {
    let pool = 12;
    vi.stubGlobal("fetch", vi.fn(async (path: string, options?: RequestInit) => {
      if (path === "/api/admin/companies/company-a/credits/return" && options?.method === "POST") {
        pool -= (JSON.parse(String(options.body)) as { amount: number }).amount;
        return { ok: true, status: 200, json: async () => ({ type: "returned_to_owner" }) } as Response;
      }
      const body = path === "/api/admin/companies"
        ? [{ id: "company-a", name: "Company A", credit_pool: pool, active: true }]
        : path.startsWith("/api/credits/ledger") ? [] : null;
      if (body === null) throw new Error(`Unexpected request: ${path}`);
      return { ok: true, status: 200, json: async () => body } as Response;
    }));
    render(<MemoryRouter><AuthProvider initialAuth={{ role: "product_owner" }}><OwnerCreditsPage /></AuthProvider></MemoryRouter>);
    fireEvent.click(screen.getByRole("button", { name: "Credit remover" }));
    fireEvent.change(await screen.findByRole("combobox", { name: "Company" }), { target: { value: "company-a" } });
    fireEvent.change(screen.getByRole("spinbutton", { name: "Credits to return" }), { target: { value: "5" } });
    fireEvent.click(screen.getByRole("button", { name: "Return credits" }));
    expect(await screen.findByRole("status")).toHaveTextContent("5 unused credits returned from Company A.");
    expect(pool).toBe(7);
    expect(vi.mocked(fetch).mock.calls.some(([path]) => path === "/api/admin/companies/company-a/credits/return")).toBe(true);
  });
});
