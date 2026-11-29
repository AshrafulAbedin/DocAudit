import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as api from "@/lib/api";
import { clearSession, setSession } from "@/lib/auth";

import { InvoiceReview } from "./invoice-review";

vi.mock("next/navigation", () => ({ useParams: () => ({ id: "inv-1" }) }));
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

function invoice(overrides: Partial<api.InvoiceOut> = {}): api.InvoiceOut {
  return {
    id: "inv-1",
    document_id: "doc-1",
    seq: 1,
    invoice_number: "INV-1",
    invoice_date: "2026-11-01",
    supplier_name: "ACME Supplies Ltd",
    customer_name: null,
    total: "1190.00",
    currency: "USD",
    status: "needs_review",
    version: 3,
    created_at: "2026-11-28T10:00:00Z",
    updated_at: "2026-11-28T10:00:00Z",
    page_start: 1,
    page_end: 1,
    source_sheet: null,
    source_row: null,
    subtotal: "1000.00",
    tax: "150.00",
    discount: null,
    shipping: null,
    raw_values: { total: "1,190.00" },
    field_confidence: { total: 0.55 },
    // "ACME" + newline is 5 characters: the quote is text[5:19]
    evidence: { total: { page: 1, quote: "Total 1,190.00", start: 5, end: 19 } },
    extraction_method: "llm",
    document_kind: "invoice",
    model_name: "claude-opus-5-5",
    prompt_version: "extract_invoice_v1",
    warnings: [],
    line_items: [],
    issues: [
      {
        id: "iss-1",
        invoice_id: "inv-1",
        rule_code: "TOTAL_MISMATCH",
        severity: "error",
        field: "total",
        message: "Subtotal + tax - discount + shipping does not equal the total",
        expected: "1150.00",
        actual: "1190.00",
        details: {},
        resolved: false,
        resolved_by: null,
        resolved_at: null,
        created_at: "2026-11-28T10:00:00Z",
      },
    ],
    ...overrides,
  };
}

function renderReview() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <InvoiceReview />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.restoreAllMocks();
  setSession("t", 3600, { id: "me", email: "rev@example.com", role: "reviewer" });
  vi.spyOn(api, "getCorrections").mockResolvedValue([]);
  vi.spyOn(api, "getPage").mockResolvedValue({
    page_no: 1,
    sheet_name: null,
    method: "text_layer",
    text: "ACME\nTotal 1,190.00 USD",
    ocr_confidence: null,
    preprocess: null,
    has_image: false,
  });
});
afterEach(() => clearSession());

describe("InvoiceReview", () => {
  it("names a delivery challan's fields as a challan does", async () => {
    vi.spyOn(api, "getInvoice").mockResolvedValue(
      invoice({ document_kind: "delivery_challan", supplier_name: "Abul Khair Steel" }),
    );
    renderReview();

    expect(await screen.findByLabelText("Sender")).toHaveValue("Abul Khair Steel");
    expect(screen.getByLabelText("Receiver")).toBeInTheDocument();
    expect(screen.getByLabelText("Challan number")).toBeInTheDocument();
    expect(screen.getByText("Delivery challan")).toBeInTheDocument();
    expect(screen.queryByLabelText("Supplier")).not.toBeInTheDocument();
  });

  it("shows the values, the printed text, the confidence and the open issue", async () => {
    vi.spyOn(api, "getInvoice").mockResolvedValue(invoice());
    renderReview();

    expect(await screen.findByLabelText("Total")).toHaveValue("1190.00");
    expect(screen.getByLabelText("Invoice date")).toHaveValue("01-11-2026");
    expect(screen.getByText("1,190.00")).toBeInTheDocument(); // as printed
    expect(screen.getByTitle("Extraction confidence")).toHaveTextContent("55%");
    expect(screen.getAllByText(/does not equal the total/).length).toBeGreaterThan(0);
    expect(screen.getByText("1 open")).toBeInTheDocument();
  });

  it("saves only what changed, with the version that was edited", async () => {
    vi.spyOn(api, "getInvoice").mockResolvedValue(invoice());
    const save = vi
      .spyOn(api, "correctInvoice")
      .mockResolvedValue(invoice({ version: 4, total: "1150.00", status: "reviewed", issues: [] }));
    const user = userEvent.setup();
    renderReview();

    const total = await screen.findByLabelText("Total");
    await user.clear(total);
    await user.type(total, "1150.00");
    const dateInput = screen.getByLabelText("Invoice date");
    await user.clear(dateInput);
    await user.type(dateInput, "15-06-2026");
    await user.type(screen.getByLabelText("Reason for the change"), "typo in scan");
    await user.click(screen.getByRole("button", { name: "Save 2 changes" }));

    await waitFor(() =>
      expect(save).toHaveBeenCalledWith("inv-1", 3, {
        changes: { total: "1150.00", invoice_date: "2026-06-15" },
        reason: "typo in scan",
        status: undefined,
      }),
    );
  });

  it("highlights the evidence in the page text", async () => {
    vi.spyOn(api, "getInvoice").mockResolvedValue(invoice());
    const user = userEvent.setup();
    const { container } = renderReview();

    await user.click(await screen.findByRole("button", { name: "Show where total was found" }));

    await waitFor(() => expect(container.querySelector("mark")).toHaveTextContent("Total 1,190.00"));
  });

  it("reloads instead of overwriting when someone else saved first", async () => {
    const getInvoice = vi.spyOn(api, "getInvoice").mockResolvedValue(invoice());
    vi.spyOn(api, "correctInvoice").mockRejectedValue(
      new api.ApiError(412, "VERSION_CONFLICT", "changed", { current_version: 4 }),
    );
    const user = userEvent.setup();
    renderReview();

    await user.type(await screen.findByLabelText("Customer"), "Northwind");
    await user.click(screen.getByRole("button", { name: "Save 1 change" }));

    await waitFor(() => expect(getInvoice).toHaveBeenCalledTimes(2));
  });

  it("marks the fields the server refused", async () => {
    vi.spyOn(api, "getInvoice").mockResolvedValue(invoice());
    vi.spyOn(api, "correctInvoice").mockRejectedValue(
      new api.ApiError(422, "INVALID_FIELD", "bad", {
        fields: { total: "expected an amount like 1150.00" },
      }),
    );
    const user = userEvent.setup();
    renderReview();

    const total = await screen.findByLabelText("Total");
    await user.clear(total);
    await user.type(total, "1,150");
    await user.click(screen.getByRole("button", { name: "Save 1 change" }));

    expect(await screen.findByText("Use an amount like 1150.00")).toBeInTheDocument();
    expect(total).toHaveAttribute("aria-invalid", "true");
  });

  it("is read-only for viewers", async () => {
    setSession("t", 3600, { id: "me", email: "v@example.com", role: "viewer" });
    vi.spyOn(api, "getInvoice").mockResolvedValue(invoice());
    renderReview();

    expect(await screen.findByLabelText("Total")).toHaveAttribute("readonly");
    expect(screen.queryByRole("button", { name: /Save/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Resolve" })).not.toBeInTheDocument();
  });
});
