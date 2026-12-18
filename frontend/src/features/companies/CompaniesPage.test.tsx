import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { App } from "../../app/App";
import { AuthProvider } from "../../lib/auth";
import type { Role } from "../../lib/roles";

function response(body: unknown): Response {
  return { ok: true, status: 200, json: async () => body } as Response;
}

function show(role: Role, path = "/companies") {
  render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider initialAuth={{ role, companyId: "platform" }}>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe("Product Owner companies page", () => {
  it("keeps registration on Companies and removes duplicate deactivation controls", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (url.endsWith("/admin/companies")) return response([{ id: "company-a", name: "Acme", credit_pool: 10 }]);
      throw new Error(`Unexpected request: ${url}`);
    }));
    show("product_owner");
    expect(screen.getByRole("button", { name: "Register company" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Manage companies" })).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Register company" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Company pools" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Assign" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Return" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Deactivate company" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Deactivated company history" })).not.toBeInTheDocument();
  });
  it("searches company names and IDs in Search company", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        if (url.endsWith("/admin/companies"))
          return response([
            { id: "company-a", name: "Acme", credit_pool: 10 },
            { id: "company-b", name: "Bravo", credit_pool: 20 },
          ]);
        throw new Error(`Unexpected request: ${url}`);
      }),
    );
    show("product_owner");
    fireEvent.click(screen.getByRole("button", { name: "Search company" }));
    expect(await screen.findByText("Acme")).toBeInTheDocument();
    fireEvent.change(
      screen.getByRole("searchbox", { name: "Find a company" }),
      { target: { value: "company-b" } },
    );
    expect(screen.queryByText("Acme")).not.toBeInTheDocument();
    expect(screen.getByText("Bravo")).toBeInTheDocument();
  });

  it("shows matching company credits in Search company", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (url.endsWith("/admin/companies")) return response([
        { id: "company-a", name: "Acme", credit_pool: 10, active: true },
        { id: "company-b", name: "Bravo", credit_pool: 20, active: false },
      ]);
      throw new Error(`Unexpected request: ${url}`);
    }));
    show("product_owner");
    fireEvent.click(screen.getByRole("button", { name: "Search company" }));
    const table = await screen.findByRole("table");
    expect(table).toHaveTextContent("Acme");
    expect(table).toHaveTextContent("20");
    fireEvent.change(screen.getByRole("searchbox", { name: "Find a company" }), { target: { value: "company-b" } });
    expect(table).not.toHaveTextContent("Acme");
    expect(table).toHaveTextContent("Bravo");
    expect(table).toHaveTextContent("Inactive");
  });

  it("allocates credits to the selected company and refreshes its pool", async () => {
    let pool = 100;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, options?: RequestInit) => {
        if (url.endsWith("/admin/companies") && !options?.body)
          return response([
            { id: "company-a", name: "Company A", credit_pool: pool },
          ]);
        if (url.endsWith("/admin/companies/company-a/credits")) {
          pool += (JSON.parse(String(options?.body)) as { amount: number })
            .amount;
          return response({ type: "given" });
        }
        throw new Error(`Unexpected request: ${url}`);
      }),
    );

    show("product_owner", "/owner/credits");
    fireEvent.click(screen.getByRole("button", { name: "Assign credit" }));
    expect(await screen.findByText("Company A")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Credit amount for Company A"), {
      target: { value: "5" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Assign" }));

    expect(
      await screen.findByText("Credits added to the company pool."),
    ).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText("105")).toBeInTheDocument());
    expect(vi.mocked(fetch)).toHaveBeenCalledWith(
      "/api/admin/companies/company-a/credits",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ amount: 5 }),
        headers: expect.objectContaining({
          Authorization: "Bearer product-owner",
        }),
      }),
    );
  });

  it("returns unused company credits and refreshes its pool", async () => {
    let pool = 10;
    vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
      if (url.endsWith("/admin/companies/company-a/credits/return")) {
        pool -= (JSON.parse(String(options?.body)) as { amount: number }).amount;
        return response({ type: "returned_to_owner" });
      }
      if (url.endsWith("/admin/companies")) return response([
        { id: "company-a", name: "Company A", credit_pool: pool, active: true },
      ]);
      throw new Error(`Unexpected request: ${url}`);
    }));
    show("product_owner", "/owner/credits");
    fireEvent.click(screen.getByRole("button", { name: "Return credits" }));
    await screen.findByText("Company A");
    fireEvent.change(screen.getByLabelText("Credits to return from Company A"), { target: { value: "3" } });
    fireEvent.click(screen.getByRole("button", { name: "Return" }));
    expect(await screen.findByText("3 unused credits returned from the company allocation.")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText("7")).toBeInTheDocument());
    expect(vi.mocked(fetch)).toHaveBeenCalledWith(
      "/api/admin/companies/company-a/credits/return",
      expect.objectContaining({ method: "POST", body: JSON.stringify({ amount: 3 }) }),
    );
  });

  it("registers a company and shows it in Search company", async () => {
    const companies: { id: string; name: string; credit_pool: number }[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, options?: RequestInit) => {
        if (url.endsWith("/admin/companies") && options?.body) {
          const { name } = JSON.parse(String(options.body)) as { name: string };
          const company = { id: "new-company", name, credit_pool: 0 };
          companies.push(company);
          return response(company);
        }
        if (url.endsWith("/admin/companies")) return response(companies);
        throw new Error(`Unexpected request: ${url}`);
      }),
    );

    show("product_owner");
    fireEvent.change(screen.getByLabelText("Company name"), {
      target: { value: "New Company" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Register" }));
    expect(await screen.findByText("Company registered.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Search company" }));
    expect(await screen.findByText("New Company")).toBeInTheDocument();
  });

  it("reuses the allocation key after an uncertain network failure", async () => {
    const keys: string[] = [];
    let attempts = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, options?: RequestInit) => {
        if (url.endsWith("/admin/companies/company-a/credits")) {
          keys.push(
            (options?.headers as Record<string, string>)["Idempotency-Key"],
          );
          attempts += 1;
          if (attempts === 1) throw new Error("Response was lost");
          return response({ type: "given" });
        }
        if (url.endsWith("/admin/companies"))
          return response([
            { id: "company-a", name: "Company A", credit_pool: 100 },
          ]);
        throw new Error(`Unexpected request: ${url}`);
      }),
    );

    show("product_owner", "/owner/credits");
    fireEvent.click(screen.getByRole("button", { name: "Assign credit" }));
    await screen.findByText("Company A");
    fireEvent.change(screen.getByLabelText("Credit amount for Company A"), {
      target: { value: "5" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Assign" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The service is unavailable",
    );
    fireEvent.click(screen.getByRole("button", { name: "Assign" }));
    await screen.findByText("Credits added to the company pool.");
    expect(keys).toHaveLength(2);
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
  });

  it.each(["employee", "credit_manager"] as const)(
    "denies the Companies route to %s",
    (role) => {
      vi.stubGlobal("fetch", vi.fn());
      show(role);
      expect(
        screen.getByRole("heading", {
          name: "You do not have access to this page",
        }),
      ).toBeInTheDocument();
      expect(fetch).not.toHaveBeenCalled();
    },
  );
});
