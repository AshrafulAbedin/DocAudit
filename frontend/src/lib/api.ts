/**
 * The only place that talks to the DocAudit API (AGENTS.md: no inline fetches in
 * components). Components use these through the TanStack Query hooks in `queries.ts`.
 *
 * Types come from the backend's OpenAPI schema (`npm run gen:api` -> api-types.ts), so a
 * changed response shape breaks the type check instead of the UI.
 *
 * Requests go to this app's own origin; next.config.ts proxies /api and /healthz to the
 * backend (no CORS, no backend URL in the browser bundle). Every request carries the login
 * token; a 401 ends the session (the pages then send you to /login).
 */
import type { FirebaseWebConfig } from "./firebase";
import createClient, { type Middleware } from "openapi-fetch";

import type { components, paths } from "./api-types";
import { clearSession, getSession, setSession, type SessionUser } from "./auth";

type Schemas = components["schemas"];
export type DocumentStatus = Schemas["DocumentStatus"];
export type FileType = Schemas["FileType"];
export type UploadResponse = Schemas["UploadResponse"];
export type UploadedDocument = Schemas["UploadedDocument"];
export type DocumentOut = Schemas["DocumentOut"];
export type DocumentPage = Schemas["Page_DocumentOut_"];
export type EventOut = Schemas["EventOut"];
export type InvoiceOut = Schemas["InvoiceOut"];
export type IssueOut = Schemas["IssueOut"];
type ErrorResponse = Schemas["ErrorResponse"];

/** An API failure with the backend's error envelope: `{"error": {code, message}}`. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly details: Record<string, unknown> = {},
  ) {
    super(message);
    this.name = "ApiError";
  }

  static from(status: number, body: unknown): ApiError {
    const error = (body as Partial<ErrorResponse> | undefined)?.error;
    return new ApiError(
      status,
      error?.code ?? "HTTP_ERROR",
      error?.message ?? `Request failed (HTTP ${status})`,
      (error?.details as Record<string, unknown> | undefined) ?? {},
    );
  }
}

const auth: Middleware = {
  onRequest({ request }) {
    const session = getSession();
    if (session) request.headers.set("Authorization", `Bearer ${session.token}`);
    return request;
  },
  onResponse({ response, request }) {
    if (response.status === 401 && !new URL(request.url).pathname.startsWith("/api/v1/auth/")) {
      clearSession(); // expired or revoked: the pages redirect to /login
    }
    return response;
  },
};

const client = createClient<paths>({
  // openapi-fetch needs an absolute URL; in the browser that's this app's origin.
  baseUrl: typeof window === "undefined" ? "http://localhost" : window.location.origin,
});
client.use(auth);

/** The data of a successful call, else an ApiError. */
function unwrap<T>(result: { data?: T; error?: unknown; response: Response }): T {
  if (result.error !== undefined || !result.response.ok || result.data === undefined) {
    throw ApiError.from(result.response.status, result.error);
  }
  return result.data;
}

export async function getHealth(): Promise<{ status: string }> {
  const data = unwrap(await client.GET("/healthz"));
  return { status: String((data as Record<string, unknown>).status ?? "unknown") };
}

// --- auth --------------------------------------------------------------------------------

export async function login(email: string, password: string): Promise<SessionUser> {
  const data = unwrap(await client.POST("/api/v1/auth/login", { body: { email, password } }));
  setSession(data.access_token, data.expires_in, data.user);
  return data.user;
}

/** What the login page may offer: the public Firebase web config, or null (passwords only). */
export async function getAuthConfig(): Promise<{ firebase: FirebaseWebConfig | null }> {
  return unwrap(await client.GET("/api/v1/auth/config"));
}

/** Trades a Firebase ID token for a DocAudit session. */
export async function firebaseLogin(idToken: string): Promise<SessionUser> {
  const data = unwrap(await client.POST("/api/v1/auth/firebase", { body: { id_token: idToken } }));
  setSession(data.access_token, data.expires_in, data.user);
  return data.user;
}

// --- documents -----------------------------------------------------------------------------

export type DocumentFilters = {
  status?: DocumentStatus[];
  file_type?: FileType[];
  q?: string;
  needs_review?: boolean;
  limit?: number;
  offset?: number;
};

export async function listDocuments(filters: DocumentFilters): Promise<DocumentPage> {
  return unwrap(await client.GET("/api/v1/documents", { params: { query: filters } }));
}

export async function getDocument(id: string): Promise<DocumentOut> {
  return unwrap(
    await client.GET("/api/v1/documents/{document_id}", { params: { path: { document_id: id } } }),
  );
}

export async function getDocumentEvents(id: string): Promise<EventOut[]> {
  return unwrap(
    await client.GET("/api/v1/documents/{document_id}/events", {
      params: { path: { document_id: id } },
    }),
  );
}

export async function getDocumentResults(id: string): Promise<InvoiceOut[]> {
  const data = unwrap(
    await client.GET("/api/v1/documents/{document_id}/results", {
      params: { path: { document_id: id } },
    }),
  );
  return data.invoices;
}

export async function reprocessDocument(
  id: string,
  options: { fromStage?: "ingest" | "extract"; force?: boolean } = {},
): Promise<DocumentOut> {
  return unwrap(
    await client.POST("/api/v1/documents/{document_id}/reprocess", {
      params: { path: { document_id: id } },
      body: { from_stage: options.fromStage ?? "ingest", force: options.force ?? false },
    }),
  );
}

export async function deleteDocument(id: string): Promise<void> {
  const result = await client.DELETE("/api/v1/documents/{document_id}", {
    params: { path: { document_id: id } },
  });
  if (result.error !== undefined || !result.response.ok) {
    throw ApiError.from(result.response.status, result.error);
  }
}

/** One file in its own request, so it gets its own progress bar and its own result.
 *  XMLHttpRequest, not fetch: fetch can't report upload progress. */
export function uploadFile(
  file: File,
  onProgress: (fraction: number) => void,
  signal?: AbortSignal,
): Promise<UploadResponse> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/v1/documents");
    const session = getSession();
    if (session) xhr.setRequestHeader("Authorization", `Bearer ${session.token}`);
    xhr.responseType = "json";
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(event.loaded / event.total);
    };
    xhr.onload = () => {
      if (xhr.status === 401) clearSession();
      if (xhr.status >= 200 && xhr.status < 300) resolve(xhr.response as UploadResponse);
      else reject(ApiError.from(xhr.status, xhr.response));
    };
    xhr.onerror = () => reject(new ApiError(0, "NETWORK_ERROR", "The upload could not reach the server"));
    xhr.onabort = () => reject(new ApiError(0, "ABORTED", "Upload cancelled"));
    signal?.addEventListener("abort", () => xhr.abort());
    const form = new FormData();
    form.append("files", file, file.name);
    xhr.send(form);
  });
}

// --- pages -----------------------------------------------------------------------------------

export type PageOut = Schemas["PageOut"];

export async function getPage(documentId: string, pageNo: number): Promise<PageOut> {
  return unwrap(
    await client.GET("/api/v1/documents/{document_id}/pages/{page_no}", {
      params: { path: { document_id: documentId, page_no: pageNo } },
    }),
  );
}

/** The page preview as a Blob (the image needs the login token, so no plain <img src>). */
export async function getPageImage(documentId: string, pageNo: number): Promise<Blob> {
  const result = await client.GET("/api/v1/documents/{document_id}/pages/{page_no}/image", {
    params: { path: { document_id: documentId, page_no: pageNo } },
    parseAs: "blob",
  });
  if (!result.response.ok || !(result.data instanceof Blob)) {
    throw ApiError.from(result.response.status, result.error);
  }
  return result.data;
}

// --- invoices --------------------------------------------------------------------------------

export type InvoiceSummary = Schemas["InvoiceSummary"];
export type InvoicePage = Schemas["Page_InvoiceSummary_"];
export type InvoiceStatus = InvoiceSummary["status"];
export type CorrectionOut = Schemas["CorrectionOut"];
export type LineItemOut = Schemas["LineItemOut"];

export type InvoiceFilters = {
  status?: InvoiceStatus[];
  supplier?: string;
  number?: string;
  q?: string;
  rule_code?: string;
  currency?: string;
  date_from?: string;
  date_to?: string;
  amount_min?: string;
  amount_max?: string;
  document_id?: string;
  sort?: string;
  limit?: number;
  offset?: number;
};

export async function listInvoices(filters: InvoiceFilters): Promise<InvoicePage> {
  return unwrap(await client.GET("/api/v1/invoices", { params: { query: filters } }));
}

export async function getInvoice(id: string): Promise<InvoiceOut> {
  return unwrap(
    await client.GET("/api/v1/invoices/{invoice_id}", { params: { path: { invoice_id: id } } }),
  );
}

export type InvoiceChanges = Record<string, string | null>;

/** A correction. `version` is the one the user edited: if someone saved in between, the
 *  API answers 412 (VERSION_CONFLICT) and nothing is changed. */
export async function correctInvoice(
  id: string,
  version: number,
  body: { changes: InvoiceChanges; reason?: string | null; status?: "reviewed" | "rejected" | null },
): Promise<InvoiceOut> {
  return unwrap(
    await client.PATCH("/api/v1/invoices/{invoice_id}", {
      params: { path: { invoice_id: id }, header: { "if-match": String(version) } },
      body: { changes: body.changes, reason: body.reason ?? null, status: body.status ?? null },
    }),
  );
}

export async function getCorrections(id: string): Promise<CorrectionOut[]> {
  return unwrap(
    await client.GET("/api/v1/invoices/{invoice_id}/corrections", {
      params: { path: { invoice_id: id } },
    }),
  );
}

export async function resolveIssue(id: string, note?: string): Promise<IssueOut> {
  return unwrap(
    await client.POST("/api/v1/validation-issues/{issue_id}/resolve", {
      params: { path: { issue_id: id } },
      body: { note: note ?? null },
    }),
  );
}

// --- search, cross-verification, stats ---------------------------------------------------------

// openapi-fetch widens the [start, end) offset tuples to number[]: typed that way here.
export type SearchHit = Omit<Schemas["SearchHit"], "highlights"> & { highlights: number[][] };
export type SearchResponse = Omit<Schemas["SearchResponse"], "hits"> & { hits: SearchHit[] };
export type SearchMode = "keyword" | "semantic" | "hybrid";

export async function search(q: string, mode: SearchMode, limit = 30): Promise<SearchResponse> {
  return unwrap(await client.GET("/api/v1/search", { params: { query: { q, mode, limit } } }));
}

export type CrossVerificationOut = Schemas["CrossVerificationOut"];

export async function createCrossVerification(
  leftDocumentId: string,
  rightDocumentId: string,
): Promise<CrossVerificationOut> {
  return unwrap(
    await client.POST("/api/v1/cross-verifications", {
      body: { left_document_id: leftDocumentId, right_document_id: rightDocumentId },
    }),
  );
}

export async function getCrossVerification(id: string): Promise<CrossVerificationOut> {
  return unwrap(
    await client.GET("/api/v1/cross-verifications/{cv_id}", { params: { path: { cv_id: id } } }),
  );
}

export type Stats = {
  documents: { total: number; by_status: Record<string, number> };
  invoices: { total: number; by_status: Record<string, number> };
  open_issues_by_rule: Record<string, number>;
  success_rate: number | null;
  processing_ms: { avg: number | null; p50: number | null; p95: number | null };
  llm_tokens: number;
  cross_verifications: number;
};

export async function getStats(): Promise<Stats> {
  return unwrap(await client.GET("/api/v1/stats")) as unknown as Stats;
}

/** The invoices matching `filters` as a CSV file (Blob). */
export async function exportInvoicesCsv(filters: InvoiceFilters): Promise<Blob> {
  const result = await client.GET("/api/v1/export/invoices.csv", {
    params: { query: { ...filters, limit: undefined, offset: undefined } as never },
    parseAs: "blob",
  });
  if (!result.response.ok || !(result.data instanceof Blob)) {
    throw ApiError.from(result.response.status, result.error);
  }
  return result.data;
}
