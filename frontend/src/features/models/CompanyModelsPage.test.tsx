import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { App } from "../../app/App";
import { AuthProvider } from "../../lib/auth";
import type { Role } from "../../lib/roles";

function response(body: unknown): Response {
  return { ok: true, status: 200, json: async () => body } as Response;
}

function show(role: Role) {
  render(
    <MemoryRouter initialEntries={["/owner/settings"]}>
      <AuthProvider initialAuth={{ role, companyId: "platform" }}>
        <App />
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe("Company model settings", () => {
  it("saves Gemini for one company and preserves Groq for another", async () => {
    const models = [
      { id: 1, level: "light", provider: "groq", model_name: "openai/gpt-oss-20b", active: true },
      { id: 2, level: "light", provider: "gemini", model_name: "gemini-3.5-flash-lite", active: false },
    ];
    const companySettings: { company_id: string; light_model_id: number | null }[] = [
      { company_id: "company-a", light_model_id: 1 },
      { company_id: "company-b", light_model_id: null },
    ];
    const requests: { url: string; body: unknown }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
      if (url.endsWith("/owner/settings") && !options?.body) return response({
        models,
        companies: [{ id: "company-a", name: "Company A" }, { id: "company-b", name: "Company B" }],
        company_settings: companySettings,
        provider_configured: { groq: true, gemini: true },
      });
      if (url.endsWith("/owner/settings/companies/company-b/light-model") && options?.method === "PUT") {
        const body = JSON.parse(String(options.body)) as { light_model_id: number | null };
        requests.push({ url, body });
        companySettings[1].light_model_id = body.light_model_id;
        return response({ company_id: "company-b", light_model_id: body.light_model_id });
      }
      throw new Error(`Unexpected request: ${url}`);
    }));

    show("product_owner");
    const select = await screen.findByLabelText("Policy answer model for Company B");
    fireEvent.change(select, { target: { value: "2" } });
    const card = select.closest("section");
    expect(card).not.toBeNull();
    fireEvent.click(card!.querySelector("button")!);
    await screen.findByText("Model selection saved for Company B.");
    expect(requests).toEqual([{
      url: "/api/owner/settings/companies/company-b/light-model",
      body: { light_model_id: 2 },
    }]);
    expect(screen.getByLabelText("Policy answer model for Company A")).toHaveValue("1");
    expect(screen.getByLabelText("Policy answer model for Company B")).toHaveValue("2");
  });

  it("does not expose owner settings to employees", async () => {
    vi.stubGlobal("fetch", vi.fn());
    show("employee");
    await waitFor(() => expect(screen.getByText("You do not have access to this page")).toBeInTheDocument());
    expect(fetch).not.toHaveBeenCalledWith("/api/owner/settings", expect.anything());
  });

  it("saves a masked company connection and assigns a tier model", async () => {
    const connections: { id: number; provider: string; display_name: string; key_suffix: string; status: string }[] = [];
    const assignments: { tier: string; connection_id: number; model_name: string; fallback_max_complexity: null }[] = [];
    const calls: { url: string; body: unknown }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
      if (url.endsWith("/owner/settings") && !options?.body) return response({
        models: [], company_settings: [], companies: [{ id: "company-a", name: "Company A" }],
        provider_configured: {},
      });
      if (url.endsWith("/owner/settings/companies/company-a/routing") && !options?.body) return response({
        connections, assignments, missing_tiers: ["simple", "medium", "complex", "fallback"],
        policy: { strong_allowed: false, auto_fallback: false, strong_for_personal_data: false },
      });
      if (url.endsWith("/owner/settings/companies/company-a/connections") && options?.method === "POST") {
        calls.push({ url, body: JSON.parse(String(options.body)) });
        connections.push({ id: 7, provider: "groq", display_name: "Company A Groq", key_suffix: "1234", status: "configured" });
        return response(connections[0]);
      }
      if (url.includes("/routing/") && options?.method === "PUT") {
        const body = JSON.parse(String(options.body)) as { connection_id: number; model_name: string; fallback_max_complexity: null };
        calls.push({ url, body });
        assignments.push({ tier: url.split("/").pop()!, ...body });
        return response(body);
      }
      throw new Error(`Unexpected request: ${url}`);
    }));
    show("product_owner");
    fireEvent.change(await screen.findByLabelText("Company"), { target: { value: "company-a" } });
    fireEvent.change(await screen.findByLabelText("Display name"), { target: { value: "Company A Groq" } });
    const keyField = screen.getByLabelText("API key");
    expect(keyField).toHaveAttribute("type", "password");
    fireEvent.change(keyField, { target: { value: "mock-secret-1234" } });
    fireEvent.click(screen.getByText("Add connection"));
    await screen.findByText(/key ending 1234/);
    expect(keyField).toHaveValue("");
    const connectionFields = screen.getAllByLabelText("Connection");
    fireEvent.change(connectionFields[0], { target: { value: "7" } });
    fireEvent.change(screen.getAllByLabelText("Model ID")[0], { target: { value: "model-a" } });
    fireEvent.click(screen.getByText("Save simple"));
    await screen.findByText("simple assignment saved.");
    expect(calls).toEqual([
      { url: "/api/owner/settings/companies/company-a/connections", body: {
        provider: "groq", display_name: "Company A Groq", api_key: "mock-secret-1234",
      } },
      { url: "/api/owner/settings/companies/company-a/routing/simple", body: {
        connection_id: 7, model_name: "model-a", fallback_max_complexity: null,
      } },
    ]);
  });
});
