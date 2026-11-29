import { describe, expect, it } from "vitest";

import { countOf, formatDate, formatDateInput, parseDateInput } from "./format";

describe("countOf", () => {
  it("uses the singular for one", () => {
    expect(countOf(1, "page")).toBe("1 page");
  });

  it("uses the plural otherwise", () => {
    expect(countOf(0, "page")).toBe("0 pages");
    expect(countOf(12, "page")).toBe("12 pages");
  });
});

describe("date formatting (DD-MM-YYYY)", () => {
  it("formats ISO dates as DD-MM-YYYY", () => {
    expect(formatDate("2026-06-15")).toBe("15-06-2026");
    expect(formatDate("2026-11-01")).toBe("01-11-2026");
    expect(formatDate(null)).toBe("—");
    expect(formatDateInput("2026-06-15")).toBe("15-06-2026");
    expect(formatDateInput(null)).toBe("");
  });

  it("parses DD-MM-YYYY and ISO dates to ISO, rejecting invalid calendar dates", () => {
    expect(parseDateInput("15-06-2026")).toBe("2026-06-15");
    expect(parseDateInput("29-02-2024")).toBe("2024-02-29");
    expect(parseDateInput("2026-06-15")).toBe("2026-06-15");
    expect(parseDateInput("29-02-2026")).toBeNull();
    expect(parseDateInput("31-04-2026")).toBeNull();
    expect(parseDateInput("15/06/2026")).toBeNull();
  });
});
