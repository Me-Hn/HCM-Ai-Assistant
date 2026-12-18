import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../../lib/auth";
import type { Role } from "../../lib/roles";
import { CreditInsightsCard } from "./CreditInsightsCard";

describe("My Credits insights", () => {
  it.each([
    ["employee", "Assigned to you", "Available to you"],
    ["credit_manager", "Granted to company", "Company pool available"],
    ["product_owner", "Granted to companies", "Company pools available"],
  ] as const)("renders authorized %s totals and usage", async (role, assignedLabel, availableLabel) => {
    vi.stubGlobal("fetch", vi.fn().mockImplementation((url: string) => Promise.resolve({
      ok: true,
      status: 200,
      json: async () => url === "/api/admin/companies" ? [{ id: "company-a", name: "Company A", credit_pool: 65 }] : ({
        role,
        assigned: 100,
        available: 65,
        employee_available: 10,
        recorded_allocations: 90,
        scope_company_id: null,
        consumed: 25,
        daily: [{ date: "2026-12-16", credits_used: 5 }],
        monthly: [{ month: "2026-12", credits_used: 25 }],
      }),
    })));
    render(
      <AuthProvider initialAuth={{ role: role as Role }}>
        <CreditInsightsCard role={role} />
      </AuthProvider>,
    );
    expect(await screen.findByText(assignedLabel)).toBeInTheDocument();
    expect(screen.getByText(availableLabel)).toBeInTheDocument();
    expect(screen.getByText("Consumed credits")).toBeInTheDocument();
    expect(screen.getByText(assignedLabel).parentElement).toHaveTextContent("90");
    if (role === "employee") expect(screen.queryByRole("img", { name: /with employees/ })).not.toBeInTheDocument();
    else {
      expect(screen.getByRole("img", { name: /with employees: 10/ })).toBeInTheDocument();
      fireEvent.click(screen.getByRole("button", { name: /With employees/ }));
      expect(screen.getByRole("status")).toHaveTextContent("10 of 100 total credits (10.0%)");
    }
    expect(screen.getByRole("img", { name: "2026-12-16: 5 credits used" })).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "2026-12: 25 credits used" })).toBeInTheDocument();
    expect(vi.mocked(fetch).mock.calls.some(([url]) => url === "/api/usage/credit-summary")).toBe(true);
  });

  it("lets Product Owner inspect one company's recorded donut values", async () => {
    vi.stubGlobal("fetch", vi.fn().mockImplementation((url: string) => Promise.resolve({
      ok: true,
      status: 200,
      json: async () => url === "/api/admin/companies"
        ? [{ id: "company-b", name: "Company B", credit_pool: 80 }]
        : ({ role: "product_owner", scope_company_id: url.includes("company_id=company-b") ? "company-b" : null,
            assigned: 100, available: 80, employee_available: 10, recorded_allocations: 90, consumed: 10,
            daily: [], monthly: [] }),
    })));
    render(<AuthProvider initialAuth={{ role: "product_owner" }}><CreditInsightsCard role="product_owner" /></AuthProvider>);
    fireEvent.change(await screen.findByRole("combobox", { name: "View company credits" }), { target: { value: "company-b" } });
    const chart = await screen.findByRole("img", { name: "In company pools: 80; with employees: 10; consumed: 10" });
    expect(chart.querySelectorAll("circle")).toHaveLength(4);
    fireEvent.click(screen.getByRole("button", { name: /Consumed 10/ }));
    expect(screen.getByRole("status")).toHaveTextContent("10 of 100 total credits (10.0%)");
    expect(vi.mocked(fetch).mock.calls.some(([url]) => url === "/api/usage/credit-summary?company_id=company-b")).toBe(true);
  });

  it("keeps tiny recorded usage readable when the company pool dominates the donut", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({ role: "credit_manager", scope_company_id: "company-a",
        assigned: 10210, available: 10001, employee_available: 77,
        recorded_allocations: 10100, consumed: 132, daily: [], monthly: [] }),
    }));
    render(<AuthProvider initialAuth={{ role: "credit_manager" }}><CreditInsightsCard role="credit_manager" /></AuthProvider>);
    expect(await screen.findByRole("img", { name: "In company pool: 10001; with employees: 77; consumed: 132" })).toBeInTheDocument();
    expect(screen.getByText("Granted to company").parentElement).toHaveTextContent("10,100");
    fireEvent.click(screen.getByRole("button", { name: /With employees/ }));
    expect(screen.getByRole("status")).toHaveTextContent("77 of 10,210 total credits (0.8%)");
    expect(screen.getByText(/Current balances plus net usage total 10,210 credits/)).toBeInTheDocument();
  });

  it("explains the Product Owner distribution when company pools dwarf the other slices", async () => {
    vi.stubGlobal("fetch", vi.fn().mockImplementation((url: string) => Promise.resolve({
      ok: true, status: 200,
      json: async () => url === "/api/admin/companies" ? [] : ({
        role: "product_owner", scope_company_id: null, assigned: 10040400,
        available: 10038434, employee_available: 1672, recorded_allocations: 10040200,
        consumed: 294, daily: [], monthly: [],
      }),
    })));
    render(<AuthProvider initialAuth={{ role: "product_owner" }}><CreditInsightsCard role="product_owner" /></AuthProvider>);
    expect(await screen.findByRole("img", { name: "In company pools: 10038434; with employees: 1672; consumed: 294" })).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "1672 credits with employees and 294 credits consumed outside company pools" })).toBeInTheDocument();
    expect(screen.getByText("Credits outside company pools: 1,966")).toBeInTheDocument();
  });

  it("shows a service error instead of an empty chart when records cannot load", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
      ok: false,
      status: 503,
      json: async () => ({ detail: "Request could not be audited" }),
    }));
    render(<AuthProvider initialAuth={{ role: "credit_manager" }}><CreditInsightsCard role="credit_manager" /></AuthProvider>);
    expect(await screen.findByText("The service could not complete the request. Please try again.")).toBeInTheDocument();
    expect(screen.queryByRole("img", { name: /In company pool/ })).not.toBeInTheDocument();
  });
});
