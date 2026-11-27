/**
 * The only place that talks to the DocAudit API (AGENTS.md: no inline fetches in
 * components). Components use these through the TanStack Query hooks in `queries.ts`.
 *
 * Types come from the backend's OpenAPI schema (`npm run gen:api` -> api-types.ts), so a
 * changed response shape breaks the type check instead of the UI.
 *
 * Requests go to this app's own origin; next.config.ts proxies /api and /healthz to the
 * backend (no CORS, no backend URL in the browser bundle).
 */
import createClient from "openapi-fetch";

import type { components, paths } from "./api-types";

export type DocumentStatus = components["schemas"]["DocumentStatus"];
export type FileType = components["schemas"]["FileType"];
export type UploadResponse = components["schemas"]["UploadResponse"];
export type UploadedDocument = components["schemas"]["UploadedDocument"];
type ErrorResponse = components["schemas"]["ErrorResponse"];

/** An API failure with the backend's error envelope: `{"error": {code, message}}`. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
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
    );
  }
}

const client = createClient<paths>({
  // openapi-fetch needs an absolute URL; in the browser that's this app's origin.
  baseUrl: typeof window === "undefined" ? "http://localhost" : window.location.origin,
});

export async function getHealth(): Promise<{ status: string }> {
  const { data, error, response } = await client.GET("/healthz");
  if (error !== undefined || !response.ok || data === undefined) {
    throw ApiError.from(response.status, error);
  }
  return { status: String((data as Record<string, unknown>).status ?? "unknown") };
}
