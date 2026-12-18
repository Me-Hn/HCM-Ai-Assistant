import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { App } from "../../app/App";
import { AuthProvider } from "../../lib/auth";
import type { Role } from "../../lib/roles";

function show(role: Role, route: string) {
  render(
    <MemoryRouter initialEntries={[route]}>
      <AuthProvider initialAuth={{ role, companyId: "company-a", employeeId: "employee-a1" }}>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe("removed credit usage routes", () => {
  it.each([
    ["employee", "/usage"],
    ["credit_manager", "/insights"],
    ["product_owner", "/owner/usage"],
  ] as const)("routes %s away from %s", async (role, route) => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (url.includes("/credits/me")) return { ok: true, status: 200, json: async () => ({ balance: 42 }) } as Response;
      if (url.includes("/credits/pool")) return { ok: true, status: 200, json: async () => [{ id: "company-a", credit_pool: 42 }] } as Response;
      if (url.includes("/usage/company/credits")) return { ok: true, status: 200, json: async () => ({ level: null }) } as Response;
      throw new Error(`Unexpected request: ${url}`);
    }));
    show(role, route);
    expect(await screen.findByText("Policy assistant")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Credit usage" })).not.toBeInTheDocument();
    expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes("/usage/admin/"))).toBe(false);
  });
});
