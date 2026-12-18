import { getAuthContext, getRequestToken, type AuthContext } from "./auth";
import type { Identity } from "./types";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

type RequestOptions = {
  method?: "GET" | "POST" | "PUT";
  body?: object | FormData;
  idempotencyKey?: string;
  signal?: AbortSignal;
  timeoutMs?: number;
  responseType?: "json" | "file";
};

export type DownloadedFile = { blob: Blob; filename: string };

function responseFilename(header: string | null): string {
  const encoded = header?.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
  if (encoded) {
    try {
      return (
        decodeURIComponent(encoded).split(/[\\/]/).pop() || "policy-document"
      );
    } catch {
      /* malformed name */
    }
  }
  return (
    header
      ?.match(/filename="?([^";]+)"?/i)?.[1]
      ?.split(/[\\/]/)
      .pop() || "policy-document"
  );
}

function friendlyError(status: number, detail?: string): string {
  if (status === 403 && detail?.includes("AI Assistant access")) return detail;
  if (status === 401 || status === 403)
    return "You do not have access. Switch role and try again.";
  if (status === 404) return "The requested item was not found.";
  if (status === 409) return detail?.toLowerCase().includes("credit")
    ? "You need more credits to complete this request."
    : detail || "This request could not be completed right now.";
  if (status === 413) return "The policy file is too big.";
  if (status === 415) return "Only PDF and Word policy files are allowed.";
  if (status === 422) return "Please check the form values and try again.";
  if (status >= 500)
    return "The service could not complete the request. Please try again.";
  return detail || "The request could not complete. Please try again.";
}

export async function apiRequest<T>(
  path: string,
  options: RequestOptions = {},
): Promise<T> {
  const auth = getAuthContext();
  if (!auth) throw new ApiError(401, friendlyError(401));
  return requestWithToken<T>(path, getRequestToken(auth), options);
}

// The old development form loads these mock-only lists with the credit-manager fixture.
export function developmentChoices<T>(
  path: "/dev/companies" | "/dev/employees",
): Promise<T> {
  return requestWithToken<T>(path, "credit-manager");
}

export function verifyManualIdentity(
  selection: AuthContext,
): Promise<Identity> {
  return requestWithToken("/me", getRequestToken(selection));
}

async function requestWithToken<T>(
  path: string,
  token: string,
  options: RequestOptions = {},
): Promise<T> {
  const controller = new AbortController();
  let timedOut = false;
  const onAbort = () => controller.abort();
  options.signal?.addEventListener("abort", onAbort, { once: true });
  const timeout = window.setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, options.timeoutMs ?? 20_000);
  const isForm = options.body instanceof FormData;
  try {
    const base = (import.meta.env.VITE_API_BASE_URL || "/api").replace(
      /\/$/,
      "",
    );
    const response = await fetch(`${base}${path}`, {
      method: options.method ?? "GET",
      headers: {
        Authorization: `Bearer ${token}`,
        ...(options.idempotencyKey
          ? { "Idempotency-Key": options.idempotencyKey }
          : {}),
        ...(options.body && !isForm
          ? { "Content-Type": "application/json" }
          : {}),
      },
      body: options.body
        ? isForm
          ? (options.body as FormData)
          : JSON.stringify(options.body)
        : undefined,
      credentials: "same-origin",
      signal: controller.signal,
    });
    if (!response.ok) {
      let detail: string | undefined;
      try {
        const errorBody: unknown = await response.json();
        if (
          errorBody &&
          typeof errorBody === "object" &&
          "detail" in errorBody &&
          typeof errorBody.detail === "string"
        )
          detail = errorBody.detail;
      } catch {
        /* response may not be JSON */
      }
      throw new ApiError(
        response.status,
        friendlyError(response.status, detail),
      );
    }
    if (response.status === 204) return undefined as T;
    if (options.responseType === "file")
      return {
        blob: await response.blob(),
        filename: responseFilename(response.headers.get("content-disposition")),
      } as T;
    return (await response.json()) as T;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    if (timedOut)
      throw new ApiError(0, "The request took too long. Please try again.");
    if (options.signal?.aborted) throw error;
    throw new ApiError(
      0,
      "The service is unavailable. Check your connection and try again.",
    );
  } finally {
    window.clearTimeout(timeout);
    options.signal?.removeEventListener("abort", onAbort);
  }
}
