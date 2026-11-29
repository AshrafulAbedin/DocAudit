import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { toast } from "sonner";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as api from "@/lib/api";
import { clearSession, setSession } from "@/lib/auth";

import { DocumentView } from "./document-view";
import { DocumentsTable } from "./documents-table";

const push = vi.fn();

vi.mock("next/navigation", () => ({
  useParams: () => ({ id: "doc-1" }),
  useRouter: () => ({ push }),
}));
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

function makeDoc(overrides: Partial<api.DocumentOut> = {}): api.DocumentOut {
  return {
    id: "doc-1",
    batch_id: null,
    original_filename: "march-invoice.pdf",
    file_type: "pdf",
    mime_type: "application/pdf",
    size_bytes: 2048,
    sha256: "a".repeat(64),
    status: "completed",
    error_code: null,
    error_message: null,
    page_count: 2,
    pages_done: 2,
    created_at: "2026-11-28T10:00:00Z",
    updated_at: "2026-11-28T10:00:00Z",
    completed_at: "2026-11-28T10:00:05Z",
    invoice_count: 2,
    needs_review_count: 0,
    progress: 100,
    ...overrides,
  };
}

function renderWithQuery(ui: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

beforeEach(() => {
  vi.clearAllMocks();
  setSession("t", 3600, { id: "u-1", email: "rev@example.com", role: "reviewer" });
});

afterEach(() => {
  vi.restoreAllMocks();
  clearSession();
});

describe("Document deletion", () => {
  it("confirms and deletes a document from the documents table", async () => {
    vi.spyOn(api, "listDocuments").mockResolvedValue({
      items: [makeDoc()],
      total: 1,
      limit: 25,
      offset: 0,
    });
    const remove = vi.spyOn(api, "deleteDocument").mockResolvedValue(undefined);
    const user = userEvent.setup();

    renderWithQuery(<DocumentsTable />);

    await screen.findByText("march-invoice.pdf", {}, { timeout: 5000 });
    await user.click(screen.getByRole("button", { name: "Delete march-invoice.pdf" }));
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    expect(screen.getByText(/2 extracted invoices/)).toBeInTheDocument();

    // Cancel closes the dialog without calling the API
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(remove).not.toHaveBeenCalled();

    // Confirm calls DELETE and shows a toast
    await user.click(screen.getByRole("button", { name: "Delete march-invoice.pdf" }));
    await user.click(screen.getByRole("button", { name: "Delete" }));

    await waitFor(() => expect(remove).toHaveBeenCalledWith("doc-1"));
    expect(toast.success).toHaveBeenCalledWith("Document deleted");
  });

  it("warns when deleting a document that is currently processing", async () => {
    vi.spyOn(api, "listDocuments").mockResolvedValue({
      items: [makeDoc({ status: "extracting", invoice_count: 0 })],
      total: 1,
      limit: 25,
      offset: 0,
    });
    const user = userEvent.setup();

    renderWithQuery(<DocumentsTable />);

    await screen.findByText("march-invoice.pdf", {}, { timeout: 5000 });
    await user.click(screen.getByRole("button", { name: "Delete march-invoice.pdf" }));
    expect(screen.getByText(/currently being processed/i)).toBeInTheDocument();
  });

  it("shows an error toast if deleting fails", async () => {
    vi.spyOn(api, "listDocuments").mockResolvedValue({
      items: [makeDoc()],
      total: 1,
      limit: 25,
      offset: 0,
    });
    vi.spyOn(api, "deleteDocument").mockRejectedValue(
      new api.ApiError(500, "INTERNAL_ERROR", "Server failed"),
    );
    const user = userEvent.setup();

    renderWithQuery(<DocumentsTable />);

    await screen.findByText("march-invoice.pdf", {}, { timeout: 5000 });
    await user.click(screen.getByRole("button", { name: "Delete march-invoice.pdf" }));
    await user.click(screen.getByRole("button", { name: "Delete" }));

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith("Server failed"));
  });

  it("hides delete buttons for viewers", async () => {
    setSession("t", 3600, { id: "u-2", email: "viewer@example.com", role: "viewer" });
    vi.spyOn(api, "listDocuments").mockResolvedValue({
      items: [makeDoc()],
      total: 1,
      limit: 25,
      offset: 0,
    });

    renderWithQuery(<DocumentsTable />);

    expect(await screen.findByText("march-invoice.pdf")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Delete/i })).not.toBeInTheDocument();
  });

  it("deletes from the document detail view and navigates back to /documents", async () => {
    vi.spyOn(api, "getDocument").mockResolvedValue(makeDoc());
    vi.spyOn(api, "getDocumentResults").mockResolvedValue([]);
    vi.spyOn(api, "getDocumentEvents").mockResolvedValue([]);
    const remove = vi.spyOn(api, "deleteDocument").mockResolvedValue(undefined);
    const user = userEvent.setup();

    renderWithQuery(<DocumentView />);

    await user.click(await screen.findByRole("button", { name: "Delete" }));
    const dialog = screen.getByRole("alertdialog");
    expect(dialog).toBeInTheDocument();
    await user.click(screen.getAllByRole("button", { name: "Delete" }).at(-1)!);

    await waitFor(() => expect(remove).toHaveBeenCalledWith("doc-1"));
    expect(push).toHaveBeenCalledWith("/documents");
  });

  it("hides the delete button on the document detail view for viewers", async () => {
    setSession("t", 3600, { id: "u-2", email: "viewer@example.com", role: "viewer" });
    vi.spyOn(api, "getDocument").mockResolvedValue(makeDoc());
    vi.spyOn(api, "getDocumentResults").mockResolvedValue([]);
    vi.spyOn(api, "getDocumentEvents").mockResolvedValue([]);

    renderWithQuery(<DocumentView />);

    expect(await screen.findByText("march-invoice.pdf")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete" })).not.toBeInTheDocument();
  });
});
