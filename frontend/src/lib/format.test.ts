import { describe, expect, it } from "vitest";

import { countOf } from "./format";

describe("countOf", () => {
  it("uses the singular for one", () => {
    expect(countOf(1, "page")).toBe("1 page");
  });

  it("uses the plural otherwise", () => {
    expect(countOf(0, "page")).toBe("0 pages");
    expect(countOf(12, "page")).toBe("12 pages");
  });
});
