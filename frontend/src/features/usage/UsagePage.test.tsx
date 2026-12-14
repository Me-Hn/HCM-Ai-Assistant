import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { App } from "../../app/App";
import { AuthProvider } from "../../lib/auth";
import type { Role } from "../../lib/roles";

function response(body: unknown): Response {
  return { ok: true, status: 200, json: async () => body } as Response;
}

function show(role: Role) {
  render(<MemoryRouter initialEntries={["/owner/usage"]}>
    <AuthProvider initialAuth={{ role, companyId: "platform" }}><App /></AuthProvider>
  </MemoryRouter>);
}

describe("Usage insights", () => {
  it("shows recorded totals, missing token notice, and grouped details", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (url.includes("/usage/admin/summary")) return response({ calls: 2, total_tokens: 130,
        failed_calls: 1, credits_used: 7, missing_token_calls: 1,
        company_names: { "company-a": "Acme" },
        previous: { calls: 1, total_tokens: 50, failed_calls: 0, credits_used: 3 } });
      if (url.includes("/usage/admin/timeseries")) return response([{ date: "2026-12-12", calls: 2 }]);
      if (url.includes("/usage/admin/top-companies")) return response([{ company_id: "company-a", company_name: "Acme", calls: 2 }]);
      if (url.includes("/usage/admin/failures")) return response([{ reason: "Model unavailable", calls: 1 }]);
      if (url.includes("/usage/admin/providers")) return response([{ provider: "groq", calls: 2 }]);
      if (url.includes("/usage/admin/fallbacks")) return response({ count: 0, reasons: [] });
      if (url.includes("/usage/admin/alerts")) return response([]);
      if (url.includes("/usage/admin/details")) return response([{ company_id: "company-a", company_name: "Acme", calls: 2,
        tokens: 130, failed: 1, models: [{ provider: "groq", model_name: "demo-model", calls: 2,
          tokens: 130, failed: 1, missing_token_calls: 1 }] }]);
      throw new Error(`Unexpected request: ${url}`);
    }));
    show("product_owner");
    expect(await screen.findByText(/1 calls have no token counts/)).toBeInTheDocument();
    const table = screen.getByRole("table");
    fireEvent.click(within(table).getByRole("button", { name: "Acme" }));
    expect(within(table).getByText(/groq · demo-model/)).toBeInTheDocument();
    expect(within(table).getByText("1 failed")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "View these calls" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Show all calls" })).toBeInTheDocument());
  });

  it("restricts usage insights to product owners", () => {
    vi.stubGlobal("fetch", vi.fn());
    show("employee");
    expect(screen.getByText("You do not have access to this page")).toBeInTheDocument();
    expect(fetch).not.toHaveBeenCalled();
  });
});
