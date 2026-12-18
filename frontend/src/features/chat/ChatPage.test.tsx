import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AuthProvider, setManualIdentity } from "../../lib/auth";
import { ChatPage } from "./ChatPage";

const answer = { answer: "Recovered answer", sources: [] };
function response(ok = true, status = 200, body: object = answer) {
  return {
    ok,
    status,
    json: async () => (ok ? body : { detail: "failure" }),
  } as Response;
}
function showChat() {
  return render(
    <MemoryRouter>
      <AuthProvider>
        <ChatPage />
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe("chat page", () => {
  beforeEach(() => {
    setManualIdentity({
      role: "employee",
      companyId: "company-a",
      employeeId: "employee-a1",
    });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response()));
  });

  it("disables empty Send, uses Enter to send, and keeps Shift+Enter as a newline", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText },
    });
    showChat();
    const input = screen.getByRole("textbox", { name: "Ask a question" });
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    fireEvent.change(input, { target: { value: "Question" } });
    fireEvent.click(screen.getByRole("button", { name: "Copy draft" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("Question"));
    fireEvent.keyDown(input, { key: "Enter", shiftKey: true });
    expect(fetch).not.toHaveBeenCalled();
    fireEvent.keyDown(input, { key: "Enter" });
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1));
    expect(
      JSON.parse(vi.mocked(fetch).mock.calls[0][1]?.body as string),
    ).toEqual({ question: "Question" });
    expect(await screen.findByText("Recovered answer")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Copy message" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledTimes(2));
  });

  it("shows an error and retries the same question", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValueOnce(response(false, 500))
        .mockResolvedValueOnce(response()),
    );
    showChat();
    fireEvent.change(screen.getByRole("textbox", { name: "Ask a question" }), {
      target: { value: "Question" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "service could not complete",
    );
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Recovered answer")).toBeInTheDocument();
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it("explains AI deactivation to the employee", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({
      ok: false, status: 403,
      json: async () => ({ detail: "Your AI Assistant access has been deactivated. Your remaining credits were returned to the company. Please contact your company admin." }),
    } as Response));
    showChat();
    fireEvent.change(screen.getByRole("textbox", { name: "Ask a question" }), { target: { value: "Can I ask a question?" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Your AI Assistant access has been deactivated");
  });

  it("sends only the last four history messages, cut to 500 characters", async () => {
    const seeded = Array.from({ length: 6 }, (_, index) => ({
      id: String(index),
      role: index % 2 ? "assistant" : "user",
      content: index === 5 ? "x".repeat(600) : `message-${index}`,
    }));
    sessionStorage.setItem(
      "hcm-chat-employee-company-a-employee-a1",
      JSON.stringify(seeded),
    );
    showChat();
    fireEvent.change(screen.getByRole("textbox", { name: "Ask a question" }), {
      target: { value: "Follow up" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1));
    const request = vi.mocked(fetch).mock.calls[0][1];
    const body = JSON.parse(request?.body as string) as {
      history: { content: string }[];
    };
    expect(body.history).toHaveLength(4);
    expect(body.history[0].content).toBe("message-2");
    expect(body.history[3].content).toHaveLength(500);
  });

  it("does not show another employee's saved conversation", () => {
    sessionStorage.setItem(
      "hcm-chat-employee-company-a-employee-a1",
      JSON.stringify([
        { id: "old", role: "user", content: "Employee A private question" },
      ]),
    );
    setManualIdentity({
      role: "employee",
      companyId: "company-b",
      employeeId: "employee-b1",
    });
    showChat();
    expect(
      screen.queryByText("Employee A private question"),
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: /How can I help/ }),
    ).toBeInTheDocument();
  });

  it("tracks an Excel export and downloads the completed file", async () => {
    setManualIdentity({ role: "credit_manager", companyId: "company-a" });
    const jobId = "123e4567-e89b-12d3-a456-426614174000";
    const queued = {
      answer: "Found 7 rows. Your EXCEL file is being prepared.",
      sources: [],
      export: { job_id: jobId, status: "queued", count: 7, format: "excel" },
    };
    const completed = {
      job_id: jobId,
      status: "complete",
      count: 7,
      download_url: `/exports/jobs/${jobId}/content`,
    };
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((url: string) => {
        if (url === "/api/chat/ask")
          return Promise.resolve(response(true, 200, queued));
        if (url === `/api/exports/jobs/${jobId}`)
          return Promise.resolve(response(true, 200, completed));
        if (url === `/api/exports/jobs/${jobId}/content`)
          return Promise.resolve({
            ok: true,
            status: 200,
            blob: async () => new Blob(["excel contents"]),
            headers: {
              get: () => 'attachment; filename="employee_credits.xlsx"',
            },
          } as unknown as Response);
        throw new Error(`Unexpected URL: ${url}`);
      }),
    );
    const createObjectURL = vi.fn(() => "blob:export-file");
    Object.defineProperty(URL, "createObjectURL", {
      configurable: true,
      value: createObjectURL,
    });
    Object.defineProperty(URL, "revokeObjectURL", {
      configurable: true,
      value: vi.fn(),
    });
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(function (this: HTMLAnchorElement) {
        expect(this.download).toBe("employee_credits.xlsx");
      });

    showChat();
    fireEvent.change(screen.getByRole("textbox", { name: "Ask a question" }), {
      target: { value: "Create an Excel file for employees below 200 credits" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    expect(
      await screen.findByText("🎊 Your Excel spreadsheet is ready!"),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Download Excel" }));
    await waitFor(() => expect(click).toHaveBeenCalledOnce());
    expect(createObjectURL).toHaveBeenCalledOnce();
    const fileRequest = vi
      .mocked(fetch)
      .mock.calls.find(([url]) =>
        String(url).endsWith(`/exports/jobs/${jobId}/content`),
      );
    expect(fileRequest?.[1]?.headers).toMatchObject({
      Authorization: "Bearer credit-manager",
    });
    expect(
      sessionStorage.getItem("hcm-chat-credit_manager-company-a-none"),
    ).toContain('"status":"complete"');
  });

  it("offers three formats and creates only the selected Word file", async () => {
    setManualIdentity({ role: "product_owner", companyId: "platform" });
    const jobId = "123e4567-e89b-12d3-a456-426614174001";
    vi.stubGlobal("fetch", vi.fn().mockImplementation((url: string) => {
      if (url === "/api/chat/ask") return Promise.resolve(response(true, 200, {
        answer: "Found 2 rows. Choose a file format to download the result.",
        sources: [],
        offer: { dataset: "company_employees", filters: { company_name: "company a" }, count: 2 },
      }));
      if (url === "/api/exports/jobs") return Promise.resolve(response(true, 200, {
        job_id: jobId, status: "queued", count: 2,
      }));
      if (url === `/api/exports/jobs/${jobId}`) return Promise.resolve(response(true, 200, {
        job_id: jobId, status: "complete", count: 2, download_url: `/exports/jobs/${jobId}/content`,
      }));
      throw new Error(`Unexpected URL: ${url}`);
    }));
    showChat();
    fireEvent.change(screen.getByRole("textbox", { name: "Ask a question" }), {
      target: { value: "How many employees are working in Company A? Give me a list" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByRole("button", { name: "PDF" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Excel spreadsheet" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Word document" }));
    expect(await screen.findByText("😊 Your Word document is ready!")).toBeInTheDocument();
    const jobs = vi.mocked(fetch).mock.calls.filter(([url]) => url === "/api/exports/jobs");
    expect(jobs).toHaveLength(1);
    expect(JSON.parse(jobs[0][1]?.body as string)).toEqual({
      dataset: "company_employees", filters: { company_name: "company a" }, format: "docx",
    });
    expect(screen.getByRole("button", { name: "Download Word document" })).toBeInTheDocument();
  });

  it.each([
    ["credit_manager", "credit-manager:company-b"],
    ["product_owner", "product-owner"],
  ] as const)("offers and downloads an employee PDF for %s", async (role, token) => {
    setManualIdentity(role === "credit_manager"
      ? { role, companyId: "company-b", selectedCompanyId: "company-b" }
      : { role, companyId: "platform" });
    const jobId = "123e4567-e89b-12d3-a456-426614174002";
    vi.stubGlobal("fetch", vi.fn().mockImplementation((url: string) => {
      if (url === "/api/chat/ask") return Promise.resolve(response(true, 200, {
        answer: "2 employees are working in your company. Choose PDF, Word document, or Excel spreadsheet to download the list.",
        sources: [], offer: { dataset: "company_employees", filters: { company_name: "company b" }, count: 2 },
      }));
      if (url === "/api/exports/jobs") return Promise.resolve(response(true, 200, { job_id: jobId, status: "queued", count: 2 }));
      if (url === `/api/exports/jobs/${jobId}`) return Promise.resolve(response(true, 200, { job_id: jobId, status: "complete", count: 2 }));
      if (url === `/api/exports/jobs/${jobId}/content`) return Promise.resolve({
        ok: true, status: 200, blob: async () => new Blob(["%PDF-1.4"]),
        headers: { get: () => 'attachment; filename="company_employees.pdf"' },
      } as unknown as Response);
      throw new Error(`Unexpected URL: ${url}`);
    }));
    const createObjectURL = vi.fn(() => "blob:company-pdf");
    Object.defineProperty(URL, "createObjectURL", { configurable: true, value: createObjectURL });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: vi.fn() });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      expect(this.download).toBe("company_employees.pdf");
    });
    showChat();
    fireEvent.change(screen.getByRole("textbox", { name: "Ask a question" }), {
      target: { value: "how many employees now working in my company , make a file." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    fireEvent.click(await screen.findByRole("button", { name: "PDF" }));
    expect(await screen.findByText("🎉 Your PDF report is ready!")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Download PDF" }));
    await waitFor(() => expect(click).toHaveBeenCalledOnce());
    expect(createObjectURL).toHaveBeenCalledOnce();
    const jobRequest = vi.mocked(fetch).mock.calls.find(([url]) => url === "/api/exports/jobs");
    expect(JSON.parse(jobRequest?.[1]?.body as string).format).toBe("pdf");
    expect(jobRequest?.[1]?.headers).toMatchObject({ Authorization: `Bearer ${token}` });
  });

  it("shows when an export job is no longer available", async () => {
    setManualIdentity({ role: "credit_manager", companyId: "company-a" });
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValueOnce(
          response(true, 200, {
            answer: "Your EXCEL file is being prepared.",
            sources: [],
            export: {
              job_id: "missing",
              status: "queued",
              count: 7,
              format: "excel",
            },
          }),
        )
        .mockResolvedValueOnce(response(false, 404)),
    );
    showChat();
    fireEvent.change(screen.getByRole("textbox", { name: "Ask a question" }), {
      target: { value: "Create an Excel file" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(
      await screen.findByText(
        "Export is no longer available. Please request it again.",
      ),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Download Excel" }),
    ).not.toBeInTheDocument();
  });
});
