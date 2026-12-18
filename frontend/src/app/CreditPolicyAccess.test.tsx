import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../lib/auth";
import { App } from "./App";

function show(
  role: "employee" | "credit_manager" | "product_owner",
  path: string,
) {
  render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider
        initialAuth={{
          role,
          companyId: "company-a",
          employeeId: "employee-a1",
        }}
      >
        <App />
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe("credit and policy route access", () => {
  it("shows Product Owner Credit History with five sections and no company registration", () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => [] }));
    show("product_owner", "/credits");
    const sections = screen.getByRole("navigation", { name: "Credit History sections" });
    expect(within(sections).getAllByRole("button")).toHaveLength(5);
    expect(within(sections).getByRole("button", { name: "Activate company" })).toBeInTheDocument();
    expect(within(screen.getByRole("navigation", { name: "AI Assistant pages" })).getByRole("link", { name: "Manage Credits" })).toHaveAttribute("href", "/owner/credits");
    expect(within(screen.getByRole("main")).queryByRole("link", { name: "Manage Credits" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Register company" })).not.toBeInTheDocument();
  });

  it("keeps Manage Credits free of the company-management shortcut", () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, status: 200, json: async () => [] }));
    show("product_owner", "/owner/credits");
    expect(screen.getByRole("heading", { name: "Manage Credits" })).toBeInTheDocument();
    const sections = screen.getByRole("navigation", { name: "Manage Credits sections" });
    expect(within(sections).getAllByRole("button")).toHaveLength(4);
    expect(within(sections).getByRole("button", { name: "Credit insights" })).toBeInTheDocument();
    expect(within(sections).getByRole("button", { name: "Credit company breakdown" })).toBeInTheDocument();
    expect(within(sections).getByRole("button", { name: "Assign credit" })).toBeInTheDocument();
    expect(within(sections).getByRole("button", { name: "Return credits" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Manage company credits" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "View credit history" })).not.toBeInTheDocument();
  });

  it("keeps activation and history inside the Deactivate Employee page", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => ({
      ok: true, status: 200,
      json: async () => url.endsWith("/company/employees")
        ? [{ id: "a1", name: "Alice", role: "employee", credit_balance: 8, active: true },
          { id: "a2", name: "Ben", role: "employee", credit_balance: 12, active: true }]
        : [],
    })));
    show("credit_manager", "/credits");
    const sections = screen.getByRole("navigation", { name: "My Credits sections" });
    expect(within(sections).getAllByRole("button")).toHaveLength(4);
    expect(screen.queryByRole("searchbox", { name: "Search employees" })).not.toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "Employee name" })).not.toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "Employee to deactivate" })).not.toBeInTheDocument();
    for (const name of ["Search Employee", "Register Employee", "Deactivate Employee"]) {
      expect(screen.getByRole("link", { name })).toBeInTheDocument();
    }
    expect(screen.queryByRole("link", { name: "Active Employee" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Deactivated Employee History" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("link", { name: "Search Employee" }));
    const table = await screen.findByRole("table");
    expect(within(table).getByText("Alice")).toBeInTheDocument();
    fireEvent.change(screen.getByRole("searchbox", { name: "Search employees" }), { target: { value: "Ben" } });
    expect(within(table).queryByText("Alice")).not.toBeInTheDocument();
    expect(within(table).getByText("Ben")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("link", { name: "Register Employee" }));
    expect(screen.getByRole("textbox", { name: "Employee name" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("link", { name: "Deactivate Employee" }));
    expect(screen.getByRole("combobox", { name: "Employee to deactivate" })).toBeInTheDocument();
    const deactivationSections = screen.getByRole("navigation", { name: "Deactivate Employee sections" });
    expect(within(deactivationSections).getAllByRole("button")).toHaveLength(3);
    expect(screen.queryByRole("heading", { name: "Deactivated employee history" })).not.toBeInTheDocument();
    expect(screen.getByRole("searchbox", { name: "Search active employees" })).toBeInTheDocument();
    fireEvent.click(within(deactivationSections).getByRole("button", { name: "Active Employee" }));
    expect(screen.getByRole("searchbox", { name: "Search deactivated employees" })).toBeInTheDocument();
    fireEvent.click(within(deactivationSections).getByRole("button", { name: "Deactivated Employee History" }));
    expect(screen.getByRole("searchbox", { name: "Search deactivation history" })).toBeInTheDocument();
  });

  it("deactivates an employee from its own page and retains history", async () => {
    let deactivated = false;
    let active = true;
    let balance = 8;
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (url.endsWith("/company/employees/a1/deactivate")) { deactivated = true; active = false; balance = 0; }
      if (url.endsWith("/company/employees/a1/activate")) active = true;
      return {
        ok: true, status: 200,
        json: async () => url.endsWith("/company/employees")
          ? [{ id: "a1", name: "Alice", role: "employee", credit_balance: balance, active,
              ...(deactivated ? { deactivated_at: "2026-12-17T10:00:00Z", reclaimed_credits: 8 } : {}) }]
          : [],
      };
    }));
    show("credit_manager", "/employees/deactivate");
    fireEvent.change(await screen.findByRole("combobox", { name: "Employee to deactivate" }), { target: { value: "a1" } });
    fireEvent.click(screen.getByRole("button", { name: "Review deactivation" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm deactivation" }));
    expect(await screen.findByText(/Employee AI Assistant access deactivated/)).toBeInTheDocument();
    const deactivationSections = screen.getByRole("navigation", { name: "Deactivate Employee sections" });
    fireEvent.click(within(deactivationSections).getByRole("button", { name: "Deactivated Employee History" }));
    expect(within(screen.getByRole("table")).getByText("8")).toBeInTheDocument();
    fireEvent.change(screen.getByRole("searchbox", { name: "Search deactivation history" }), { target: { value: "no match" } });
    expect(screen.getByText("No deactivation records match your search.")).toBeInTheDocument();
    fireEvent.click(within(deactivationSections).getByRole("button", { name: "Active Employee" }));
    fireEvent.change(screen.getByRole("searchbox", { name: "Search deactivated employees" }), { target: { value: "Ali" } });
    expect(within(screen.getByRole("table")).getByText("Alice")).toBeInTheDocument();
    expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url) === "/api/company/employees/a1/deactivate")).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Activate" }));
    expect(await screen.findByText(/Employee AI Assistant access activated/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Activate" })).not.toBeInTheDocument();
    fireEvent.click(within(deactivationSections).getByRole("button", { name: "Deactivated Employee History" }));
    expect(within(screen.getByRole("table")).getByText("Active")).toBeInTheDocument();
    expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url) === "/api/company/employees/a1/activate")).toBe(true);
  });

  it("registers an employee from its own page", async () => {
    const names = ["Alice"];
    vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
      if (url.endsWith("/company/employees") && options?.method === "POST") {
        names.push((JSON.parse(String(options.body)) as { name: string }).name);
      }
      return {
        ok: true, status: 200,
        json: async () => url.endsWith("/company/employees")
          ? names.map((name, index) => ({ id: `a${index + 1}`, name, role: "employee", credit_balance: 0 }))
          : [],
      };
    }));
    show("credit_manager", "/employees/register");
    fireEvent.change(await screen.findByRole("textbox", { name: "Employee name" }), { target: { value: "Ben" } });
    fireEvent.click(screen.getByRole("button", { name: "Register" }));
    expect(await screen.findByText("Employee registered. You can now assign credits.")).toBeInTheDocument();
    expect(names).toEqual(["Alice", "Ben"]);
  });

  it("keeps credit returns in My Credits", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => ({
      ok: true, status: 200,
      json: async () => url.endsWith("/company/employees")
        ? [{ id: "a1", name: "Alice", role: "employee", credit_balance: 8 }]
        : [],
    })));
    show("credit_manager", "/credits");
    const sections = screen.getByRole("navigation", { name: "My Credits sections" });
    fireEvent.click(within(sections).getByRole("button", { name: "Return credits" }));
    fireEvent.change(await screen.findByRole("combobox", { name: "Employee" }), { target: { value: "a1" } });
    fireEvent.change(screen.getByRole("spinbutton", { name: "Credits to return" }), { target: { value: "3" } });
    fireEvent.click(screen.getByRole("button", { name: "Return to company pool" }));
    expect(await screen.findByText("3 credits returned to the company pool.")).toBeInTheDocument();
    expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url) === "/api/credits/return")).toBe(true);
  });

  it.each(["employee", "product_owner"] as const)("blocks %s from employee management", (role) => {
    vi.stubGlobal("fetch", vi.fn());
    show(role, "/employees/deactivate");
    expect(screen.getByText("You do not have access to this page")).toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalled();
  });

  it("blocks direct employee policy navigation without loading policy data", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        json: async () => ({ balance: 4 }),
      }),
    );
    show("employee", "/policies");
    expect(
      screen.getByText("You do not have access to this page"),
    ).toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalled();
  });

  it("keeps manager allocation available without requesting credit history", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => ({
        ok: true,
        status: 200,
        json: async () =>
          url.endsWith("/credits/pool")
            ? [{ id: "company-a", credit_pool: 8 }]
            : [],
      })),
    );
    show("credit_manager", "/credits");
    expect(await screen.findByText("Assign credits")).toBeInTheDocument();
    expect(screen.queryByRole("status", { name: "Company pool: 8" })).not.toBeInTheDocument();
    expect(
      vi
        .mocked(fetch)
        .mock.calls.every(([url]) => !String(url).includes("/credits/ledger")),
    ).toBe(true);
  });

  it("loads credit history only for the product owner", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        json: async () => [
          {
            id: "move-1",
            time: "2026-12-14",
            type: "charged",
            company_id: "company-a",
            user_id: "employee-a1",
            amount: 2,
            balance_after: 6,
          },
        ],
      }),
    );
    show("product_owner", "/credits");
    fireEvent.click(screen.getByRole("button", { name: "Credit remover" }));
    expect(await screen.findByText("charged")).toBeInTheDocument();
    expect(vi.mocked(fetch).mock.calls.some(([url]) => url === "/api/credits/ledger")).toBe(true);
  });
});
