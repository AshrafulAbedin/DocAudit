import { describe, expect, it } from "vitest";

import { isActive } from "@/components/site/nav";

import { ApiError } from "./api";

describe("ApiError.from", () => {
  it("reads the backend's error envelope", () => {
    const error = ApiError.from(415, {
      error: { code: "UNSUPPORTED_TYPE", message: "Unsupported file type", details: {} },
    });

    expect(error).toMatchObject({ status: 415, code: "UNSUPPORTED_TYPE" });
    expect(error.message).toBe("Unsupported file type");
  });

  it("falls back when the body isn't an envelope (e.g. a proxy error page)", () => {
    const error = ApiError.from(502, "<html>Bad Gateway</html>");

    expect(error).toMatchObject({ status: 502, code: "HTTP_ERROR" });
    expect(error.message).toBe("Request failed (HTTP 502)");
  });
});

describe("isActive", () => {
  it.each([
    ["/", "/", true],
    ["/documents", "/", false],
    ["/documents", "/documents", true],
    ["/documents/123", "/documents", true],
    ["/documents-old", "/documents", false],
  ])("%s under %s -> %s", (pathname, href, expected) => {
    expect(isActive(pathname, href)).toBe(expected);
  });
});
