import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../../lib/auth";
import { CREDIT_BALANCE_CHANGED, CreditIndicator } from "./CreditIndicator";

function show(role: "employee" | "credit_manager" | "product_owner") {
  render(
    <AuthProvider
      initialAuth={{ role, companyId: "company-a", employeeId: "employee-a1" }}
    >
      <CreditIndicator />
    </AuthProvider>,
  );
}

describe("credit indicator", () => {
  it("shows loading, zero, then unavailable after a failed refresh", async () => {
    let resolve!: (value: Response) => void;
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockImplementationOnce(
          () =>
            new Promise<Response>((done) => {
              resolve = done;
            }),
        )
        .mockRejectedValueOnce(new Error("offline")),
    );
    show("employee");
    expect(
      screen.getByRole("status", { name: "Available credits: Loading" }),
    ).toBeInTheDocument();
    resolve({
      ok: true,
      status: 200,
      json: async () => ({ balance: 0 }),
    } as Response);
    expect(
      await screen.findByRole("status", { name: "Available credits: 0" }),
    ).toBeInTheDocument();
    fireEvent(window, new Event(CREDIT_BALANCE_CHANGED));
    expect(
      await screen.findByRole("status", {
        name: "Available credits: Unavailable",
      }),
    ).toBeInTheDocument();
    expect(
      vi
        .mocked(fetch)
        .mock.calls.every(([url]) => String(url).endsWith("/credits/me")),
    ).toBe(true);
  });

  it("reads only the authorized company pool for credit managers", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValue({
          ok: true,
          status: 200,
          json: async () => [{ id: "company-a", credit_pool: 7 }],
        }),
    );
    show("credit_manager");
    expect(
      await screen.findByRole("status", { name: "Company pool: 7" }),
    ).toBeInTheDocument();
    expect(vi.mocked(fetch).mock.calls[0][0]).toBe("/api/credits/pool");
  });

  it("shows the sum of authorized company pools to a product owner", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => [
        { id: "company-a", credit_pool: 20 },
        { id: "company-b", credit_pool: 22 },
      ],
    }));
    show("product_owner");
    expect(await screen.findByRole("status", { name: "Company pools: 42" })).toBeInTheDocument();
    expect(vi.mocked(fetch).mock.calls[0][0]).toBe("/api/credits/pool");
  });
});
