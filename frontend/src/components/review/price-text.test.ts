import { describe, expect, it } from "vitest";

import { fieldName, priceText } from "./invoice-review";

describe("priceText", () => {
  it.each([
    ["85", "85.00"],
    ["85.5", "85.50"],
    ["85.00", "85.00"],
    ["12.3456", "12.3456"], // more precision is kept, never rounded
    ["-3", "-3.00"],
    ["0", "0.00"],
  ])("%s is shown as %s", (raw, shown) => {
    expect(priceText(raw)).toBe(shown);
  });

  it("leaves missing and unexpected values alone", () => {
    expect(priceText(null)).toBe("");
    expect(priceText("1e3")).toBe("1e3");
  });
});

describe("fieldName", () => {
  it.each([
    ["supplier_name", "invoice", "Supplier"],
    ["supplier_name", "delivery_challan", "Sender"],
    ["customer_name", "delivery_challan", "Receiver"],
    ["total", "delivery_challan", "Total"],
    ["line_items[0].amount", "invoice", "line items[0].amount"],
  ] as const)("%s on a %s is %s", (path, kind, label) => {
    expect(fieldName(path, { document_kind: kind })).toBe(label);
  });
});
