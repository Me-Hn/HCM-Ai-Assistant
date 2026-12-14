import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { App } from "../../app/App";
import { AuthProvider } from "../../lib/auth";
import type { Role } from "../../lib/roles";

function response(body: unknown): Response {
  return { ok: true, status: 200, json: async () => body } as Response;
}

function show(role: Role) {
  return render(
    <MemoryRouter initialEntries={["/overview"]}>
      <AuthProvider initialAuth={{ role, companyId: role === "product_owner" ? "platform" : "company-a", selectedCompanyId: role === "credit_manager" ? "company-a" : undefined }}>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  );
}

function metric(label: string): HTMLElement {
  const card = screen.getAllByText(label).find((element) => element.classList.contains("overview-metric-label"))?.closest("section");
  expect(card).not.toBeNull();
  return card as HTMLElement;
}

describe("role-specific overview", () => {
  it("shows product owner pool insights from authorized company data", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (url.endsWith("/admin/companies")) return response([
        { id: "a", name: "Company A", credit_pool: 40 },
        { id: "b", name: "Company B", credit_pool: 0 },
        { id: "c", name: "Company C", credit_pool: 180 },
      ]);
      throw new Error(`Unexpected request: ${url}`);
    }));

    show("product_owner");
    expect(await screen.findByText("Registered companies")).toBeInTheDocument();
    expect(metric("Registered companies")).toHaveTextContent("3");
    expect(metric("Credits in company pools")).toHaveTextContent("220");
    expect(metric("Below 100 credits")).toHaveTextContent("2");
    expect(metric("Empty pools")).toHaveTextContent("1");
    expect(screen.getByRole("img", { name: "33% of companies have at least 100 pool credits" })).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(vi.mocked(fetch).mock.calls[0][1]?.headers).toMatchObject({ Authorization: "Bearer product-owner" });
  });

  it("shows Admin company insights without requesting another company's data", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (url.endsWith("/credits/pool")) return response([{ id: "company-a", name: "Company A", credit_pool: 60 }]);
      if (url.endsWith("/company/employees")) return response([
        { id: "manager-a", name: "Admin", role: "credit_manager", credit_balance: 0 },
        { id: "employee-a1", name: "Alex", role: "employee", credit_balance: 0 },
        { id: "employee-a2", name: "Sam", role: "employee", credit_balance: 15 },
      ]);
      if (url.endsWith("/credits/ledger")) return response([]);
      if (url.endsWith("/policies")) return response([
        { id: "p1", status: "active" }, { id: "p2", status: "draft" },
      ]);
      throw new Error(`Unexpected request: ${url}`);
    }));

    show("credit_manager");
    expect(await screen.findByText("Employee accounts")).toBeInTheDocument();
    expect(metric("Company pool")).toHaveTextContent("60");
    expect(metric("Employee accounts")).toHaveTextContent("2");
    expect(metric("No employee credits")).toHaveTextContent("1");
    expect(metric("Active policies")).toHaveTextContent("1");
    expect(screen.getByRole("img", { name: "60 credits in the company pool and 15 in employee accounts" })).toBeInTheDocument();
    expect(vi.mocked(fetch).mock.calls.map(([url]) => String(url)).sort()).toEqual([
      "/api/company/employees", "/api/credits/ledger", "/api/credits/pool", "/api/policies",
    ]);
    for (const [, options] of vi.mocked(fetch).mock.calls)
      expect(options?.headers).toMatchObject({ Authorization: "Bearer credit-manager:company-a" });
  });

  it("shows the employee's own balance and current-price search capacity", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (url.endsWith("/credits/me")) return response({ user_id: "employee-a1", company_id: "company-a", balance: 7 });
      if (url.endsWith("/credits/ledger")) return response([
        { id: "one", time: "2026-12-14T00:00:00Z", type: "charged", amount: 4 },
        { id: "two", time: "2026-12-13T00:00:00Z", type: "refunded", amount: 2 },
        { id: "three", time: "2026-12-12T00:00:00Z", type: "assigned", amount: 10 },
      ]);
      if (url.endsWith("/credits/prices")) return response({ Standard: 2 });
      if (url.endsWith("/policies")) return response([{ id: "p1", status: "active" }]);
      throw new Error(`Unexpected request: ${url}`);
    }));

    show("employee");
    expect(await screen.findByText("My credit balance")).toBeInTheDocument();
    expect(metric("My credit balance")).toHaveTextContent("7");
    expect(metric("Standard searches")).toHaveTextContent("3");
    expect(metric("Credits used")).toHaveTextContent("2");
    expect(metric("Active policies")).toHaveTextContent("1");
    expect(screen.getByText("Credits received").closest("li")).toHaveTextContent("+10");
    expect(vi.mocked(fetch).mock.calls.map(([url]) => String(url)).sort()).toEqual([
      "/api/credits/ledger", "/api/credits/me", "/api/credits/prices", "/api/policies",
    ]);
  });
});
