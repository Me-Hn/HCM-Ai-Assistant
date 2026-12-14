import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../../app/App";
import { AuthProvider, getAuthContext } from "../../lib/auth";

const companies = [
  { id: "company-a", name: "Company A" },
  { id: "company-b", name: "Company B" },
];
const employees = [
  { id: "employee-a1", name: "Employee A One", company_id: "company-a" },
  { id: "employee-b1", name: "Employee B One", company_id: "company-b" },
];

function response(body: unknown, status = 200): Response {
  return {
    ok: status < 400,
    status,
    json: async () => body,
  } as Response;
}

function showApp() {
  return render(
    <MemoryRouter initialEntries={["/"]}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  );
}

function requestToken(index: number): string {
  const headers = vi.mocked(fetch).mock.calls[index][1]?.headers as Record<
    string,
    string
  >;
  return headers.Authorization;
}

describe("development identity flow", () => {
  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, options?: RequestInit) => {
        const token = (options?.headers as Record<string, string>)
          ?.Authorization;
        if (url.endsWith("/dev/companies")) return response(companies);
        if (url.endsWith("/dev/employees")) return response(employees);
        if (url.endsWith("/api/me")) {
          if (token === "Bearer employee:employee-b1")
            return response({
              role: "employee",
              company_id: "company-b",
              user_id: "employee-b1",
            });
          if (token === "Bearer employee")
            return response({
              role: "employee",
              company_id: "company-a",
              user_id: "employee-a1",
            });
          if (token === "Bearer credit-manager:company-b")
            return response({
              role: "credit_manager",
              company_id: "company-b",
              user_id: "manager-b",
            });
          if (token === "Bearer product-owner")
            return response({
              role: "product_owner",
              company_id: "platform",
              user_id: "product-owner",
            });
          return response({ detail: "invalid" }, 401);
        }
        if (url.endsWith("/credits/me"))
          return response({
            user_id: "employee-b1",
            company_id: "company-b",
            balance: 10,
          });
        if (url.endsWith("/credits/ledger")) return response([]);
        if (url.endsWith("/credits/pool"))
          return response([{ id: "company-b", name: "Company B", credit_pool: 80 }]);
        if (url.endsWith("/company/employees"))
          return response([{ id: "employee-b1", name: "Employee B One", role: "employee", credit_balance: 10 }]);
        if (url.endsWith("/credits/prices"))
          return response({ Simple: 1, Standard: 2, Complex: 5 });
        if (url.endsWith("/admin/companies"))
          return response([{ id: "company-a", name: "Company A", credit_pool: 70 }]);
        if (url.endsWith("/policies"))
          return response([
            {
              id: "policy-b",
              name: "Company B policy",
              version: 1,
              status: "active",
              uploaded_by: "manager-b",
              created_at: "2026-01-01",
            },
          ]);
        if (url.endsWith("/chat/ask"))
          return response({ answer: "Company B answer", sources: [] });
        return response({ detail: "missing fixture" }, 404);
      }),
    );
  });

  it("walks through role, company, and employee; validates and scopes page requests", async () => {
    showApp();
    fireEvent.click(screen.getByRole("button", { name: /^Employee / }));
    expect(await screen.findByText("Step 2 of 3")).toBeInTheDocument();
    expect(requestToken(0)).toBe("Bearer credit-manager");
    expect(requestToken(1)).toBe("Bearer credit-manager");
    fireEvent.change(screen.getByLabelText("Company"), {
      target: { value: "company-b" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(screen.getByText("Step 3 of 3")).toBeInTheDocument();
    expect(
      screen.queryByRole("option", { name: "Employee A One" }),
    ).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Choose a registered employee for this company.",
    );
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.getByLabelText("Company")).toHaveValue("company-b");
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.change(screen.getByLabelText("Registered employee"), {
      target: { value: "employee-b1" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByText("Insights at a glance")).toBeInTheDocument();
    expect(requestToken(2)).toBe("Bearer employee:employee-b1");
    expect(screen.getByText("Company: Company B")).toBeInTheDocument();
    expect(screen.getByText("Employee: Employee B One")).toBeInTheDocument();
    expect(sessionStorage.getItem("hcm-manual-identity")).not.toContain(
      "bearerToken",
    );

    fireEvent.click(screen.getByRole("link", { name: "My Credits" }));
    expect(await screen.findByText("10")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("link", { name: "Policies" }));
    expect(await screen.findByText("Company B policy")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("link", { name: "Chat" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Ask a question" }), {
      target: { value: "Policy?" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByText("Company B answer")).toBeInTheDocument();
    for (const [url, options] of vi.mocked(fetch).mock.calls) {
      if (
        !["/dev/companies", "/dev/employees"].some((path) =>
          String(url).endsWith(path),
        )
      )
        expect((options?.headers as Record<string, string>).Authorization).toBe(
          "Bearer employee:employee-b1",
        );
    }
  });

  it("skips employee for an Admin company and clears all selections on Switch role", async () => {
    showApp();
    fireEvent.click(screen.getByRole("button", { name: /^Admin company / }));
    expect(await screen.findByText("Step 2 of 2")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Company"), {
      target: { value: "company-b" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByText("Insights at a glance")).toBeInTheDocument();
    expect(
      screen.queryByLabelText("Registered employee"),
    ).not.toBeInTheDocument();
    expect(requestToken(1)).toBe("Bearer credit-manager:company-b");
    expect(screen.getByText("Company: Company B")).toBeInTheDocument();
    expect(screen.getByText("Employee: —")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("link", { name: "Switch role" }));
    expect(
      await screen.findByRole("heading", { name: "Select role" }),
    ).toBeInTheDocument();
    expect(getAuthContext()).toBeNull();
    expect(sessionStorage.getItem("hcm-manual-identity")).toBeNull();
  });

  it("lets a product owner skip both selectors", async () => {
    showApp();
    fireEvent.click(screen.getByRole("button", { name: /^Product Owner / }));
    expect(await screen.findByText("Insights at a glance")).toBeInTheDocument();
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
    expect(requestToken(0)).toBe("Bearer product-owner");
    expect(screen.getByText("Company: platform")).toBeInTheDocument();
  });

  it("retains the old default employee token when both selectors are blank", async () => {
    showApp();
    fireEvent.click(screen.getByRole("button", { name: /^Employee / }));
    await screen.findByLabelText("Company");
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    await waitFor(() =>
      expect(screen.getByText("Employee: Employee A One")).toBeInTheDocument(),
    );
    expect(requestToken(2)).toBe("Bearer employee");
  });
});
