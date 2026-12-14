import { render, screen } from "@testing-library/react";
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
  it("blocks direct employee policy navigation without loading policy data", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValue({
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
    await screen.findByRole("status", { name: "Company pool: 8" });
    expect(
      vi
        .mocked(fetch)
        .mock.calls.every(([url]) => !String(url).includes("/credits/ledger")),
    ).toBe(true);
  });

  it("loads credit history only for the product owner", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValue({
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
    show("product_owner", "/owner/credits");
    expect(await screen.findByText("charged")).toBeInTheDocument();
    expect(vi.mocked(fetch).mock.calls[0][0]).toBe("/api/credits/ledger");
  });
});
