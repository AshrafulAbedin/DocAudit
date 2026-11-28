import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import * as api from "@/lib/api";

import { UploadCenter } from "./upload-center";

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

function renderCenter() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <UploadCenter />
    </QueryClientProvider>,
  );
}

const pdf = () => new File(["%PDF-1.4"], "invoice.pdf", { type: "application/pdf" });
const txt = () => new File(["hello"], "notes.txt", { type: "text/plain" });

describe("UploadCenter", () => {
  beforeEach(() => vi.restoreAllMocks());

  it("uploads each file on its own and shows its result", async () => {
    vi.spyOn(api, "uploadFile").mockImplementation(async (file, onProgress) => {
      onProgress(0.5);
      if (file.name === "notes.txt") {
        return {
          batch_id: null,
          documents: [],
          rejected: [{ filename: "notes.txt", code: "UNSUPPORTED_TYPE", message: "Not a supported file type" }],
        };
      }
      return {
        batch_id: "b1",
        documents: [
          {
            id: "d1",
            original_filename: "invoice.pdf",
            file_type: "pdf",
            mime_type: "application/pdf",
            size_bytes: 8,
            sha256: "0".repeat(64),
            status: "queued",
            created_at: "2026-11-28T10:00:00Z",
            duplicate_of: null,
          },
        ],
        rejected: [],
      };
    });
    vi.spyOn(api, "getDocument").mockResolvedValue({
      id: "d1",
      batch_id: "b1",
      original_filename: "invoice.pdf",
      file_type: "pdf",
      mime_type: "application/pdf",
      size_bytes: 8,
      sha256: "0".repeat(64),
      status: "completed",
      error_code: null,
      error_message: null,
      page_count: 1,
      pages_done: 1,
      created_at: "2026-11-28T10:00:00Z",
      updated_at: "2026-11-28T10:00:05Z",
      completed_at: "2026-11-28T10:00:05Z",
      invoice_count: 1,
      needs_review_count: 0,
      progress: 100,
    });
    const user = userEvent.setup({ applyAccept: false });
    const { container } = renderCenter();

    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    await user.upload(input, [pdf(), txt()]);
    expect(screen.getByText("invoice.pdf")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Upload 2 files" }));

    expect(api.uploadFile).toHaveBeenCalledTimes(2); // one request per file
    expect(await screen.findByText("Not a supported file type")).toBeInTheDocument();
    expect(await screen.findByText("Completed")).toBeInTheDocument();
    expect(screen.getByText("1 invoice")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open" })).toHaveAttribute("href", "/documents/d1");
  });

  it("explains an upload the server refused", async () => {
    vi.spyOn(api, "uploadFile").mockRejectedValue(
      new api.ApiError(403, "FORBIDDEN", "This needs the reviewer role"),
    );
    const user = userEvent.setup();
    const { container } = renderCenter();
    await user.upload(container.querySelector('input[type="file"]') as HTMLInputElement, pdf());
    await user.click(screen.getByRole("button", { name: "Upload 1 file" }));
    await waitFor(() => expect(screen.getByText("This needs the reviewer role")).toBeInTheDocument());
  });

  it("lets a waiting file be removed", async () => {
    const user = userEvent.setup();
    const { container } = renderCenter();
    await user.upload(container.querySelector('input[type="file"]') as HTMLInputElement, pdf());
    await user.click(screen.getByRole("button", { name: "Remove invoice.pdf" }));
    expect(screen.queryByText("invoice.pdf")).not.toBeInTheDocument();
  });
});
