"use client";

import { ChevronLeft, ChevronRight, RefreshCw, RotateCcw, Search } from "lucide-react";
import Link from "next/link";
import { useDeferredValue, useState } from "react";
import { toast } from "sonner";

import { StatusBadge } from "@/components/documents/status-badge";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { ApiError, type DocumentStatus, type FileType } from "@/lib/api";
import { hasRole } from "@/lib/auth";
import { countOf, formatBytes, formatDateTime } from "@/lib/format";
import { isActive, useDocuments, useReprocess, useSession } from "@/lib/queries";
import { cn } from "@/lib/utils";

const PAGE_SIZE = 25;

const FILTERS: { key: string; label: string; status: DocumentStatus[] }[] = [
  { key: "all", label: "All", status: [] },
  {
    key: "processing",
    label: "Processing",
    status: ["queued", "ingesting", "ocr", "extracting", "validating"],
  },
  { key: "review", label: "Needs review", status: ["needs_review"] },
  { key: "completed", label: "Completed", status: ["completed"] },
  { key: "failed", label: "Failed", status: ["failed"] },
];

const TYPES: { value: FileType | ""; label: string }[] = [
  { value: "", label: "All types" },
  { value: "pdf", label: "PDF" },
  { value: "image", label: "JPG / PNG" },
  { value: "tiff", label: "TIFF" },
  { value: "xlsx", label: "XLSX" },
  { value: "xls", label: "XLS" },
  { value: "csv", label: "CSV" },
];

export function DocumentsTable() {
  const [filter, setFilter] = useState("all");
  const [fileType, setFileType] = useState<FileType | "">("");
  const [text, setText] = useState("");
  const [page, setPage] = useState(0);
  const q = useDeferredValue(text.trim());
  const session = useSession();
  const canReprocess = hasRole(session, "reviewer");

  const status = FILTERS.find((f) => f.key === filter)?.status ?? [];
  const query = useDocuments({
    status,
    file_type: fileType ? [fileType] : [],
    q: q.length >= 2 ? q : undefined,
    limit: PAGE_SIZE,
    offset: page * PAGE_SIZE,
  });
  const data = query.data;
  const pages = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;

  function choose(update: () => void) {
    update();
    setPage(0);
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-3">
        <div role="group" aria-label="Status" className="flex flex-wrap gap-2">
          {FILTERS.map((f) => (
            <button
              key={f.key}
              type="button"
              aria-pressed={filter === f.key}
              onClick={() => choose(() => setFilter(f.key))}
              className={cn(
                "h-9 rounded-full border px-4 text-sm font-semibold transition-colors duration-150",
                filter === f.key
                  ? "border-brand bg-brand text-on-brand"
                  : "bg-card text-muted-foreground hover:bg-surface-hover hover:text-brand-text",
              )}
            >
              {f.label}
            </button>
          ))}
        </div>
        <select
          aria-label="File type"
          value={fileType}
          onChange={(e) => choose(() => setFileType(e.target.value as FileType | ""))}
          className="h-9 rounded-[10px] border bg-card px-3 text-sm"
        >
          {TYPES.map((t) => (
            <option key={t.label} value={t.value}>
              {t.label}
            </option>
          ))}
        </select>
        <label className="relative ms-auto">
          <span className="sr-only">Search file names</span>
          <Search
            className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground"
            strokeWidth={1.75}
            aria-hidden
          />
          <input
            type="search"
            placeholder="File name"
            value={text}
            onChange={(e) => choose(() => setText(e.target.value))}
            className="h-9 w-56 rounded-[10px] border bg-card ps-9 pe-3 text-sm"
          />
        </label>
        <Button
          variant="ghost"
          size="icon"
          aria-label="Refresh"
          onClick={() => void query.refetch()}
          disabled={query.isFetching}
        >
          <RefreshCw
            className={cn(query.isFetching && "animate-spin")}
            strokeWidth={1.75}
            aria-hidden
          />
        </Button>
      </div>

      {query.isError ? (
        <p role="alert" className="rounded-xl bg-danger-soft px-4 py-3 text-danger">
          {query.error instanceof ApiError ? query.error.message : "The list could not be loaded."}
        </p>
      ) : (
        <div className="overflow-x-auto rounded-2xl border bg-card shadow-xs">
          <table className="w-full min-w-[52rem] text-sm">
            <thead className="border-b bg-surface-soft text-left text-xs tracking-wide text-muted-foreground uppercase">
              <tr>
                <th className="px-4 py-3 font-semibold">File</th>
                <th className="px-4 py-3 font-semibold">Status</th>
                <th className="px-4 py-3 text-right font-semibold">Invoices</th>
                <th className="px-4 py-3 font-semibold">Uploaded</th>
                <th className="px-4 py-3">
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {data?.items.map((doc) => (
                <tr key={doc.id} className="border-b last:border-0 hover:bg-surface-hover">
                  <td className="max-w-[22rem] px-4 py-3">
                    <Link
                      href={`/documents/${doc.id}`}
                      className="block truncate font-semibold text-heading hover:underline"
                    >
                      {doc.original_filename}
                    </Link>
                    <span className="text-xs text-muted-foreground uppercase">
                      {doc.file_type} · {formatBytes(doc.size_bytes)}
                      {doc.page_count ? ` · ${countOf(doc.page_count, "page")}` : ""}
                    </span>
                  </td>
                  <td className="px-4 py-3">
                    <div className="flex w-44 flex-col gap-1.5">
                      <StatusBadge status={doc.status} />
                      {isActive(doc.status) && (
                        <Progress value={doc.progress} aria-label="Progress" />
                      )}
                      {doc.status === "failed" && (
                        <span className="truncate text-xs text-danger" title={doc.error_message ?? ""}>
                          {doc.error_code}
                        </span>
                      )}
                    </div>
                  </td>
                  <td className="px-4 py-3 text-right tabular-nums">
                    {doc.invoice_count}
                    {doc.needs_review_count > 0 && (
                      <span className="ms-1 text-warning">({doc.needs_review_count} to review)</span>
                    )}
                  </td>
                  <td className="px-4 py-3 whitespace-nowrap text-muted-foreground">
                    {formatDateTime(doc.created_at)}
                  </td>
                  <td className="px-4 py-3 text-right">
                    {doc.status === "failed" && canReprocess && <ReprocessButton id={doc.id} />}
                  </td>
                </tr>
              ))}
              {data && data.items.length === 0 && (
                <tr>
                  <td colSpan={5} className="px-4 py-12 text-center text-muted-foreground">
                    No documents{filter !== "all" || fileType || q ? " match these filters" : " yet"}
                    .{" "}
                    {filter === "all" && !fileType && !q && (
                      <Link href="/upload" className="font-semibold text-brand-text hover:underline">
                        Upload some
                      </Link>
                    )}
                  </td>
                </tr>
              )}
              {!data &&
                Array.from({ length: 4 }, (_, i) => (
                  <tr key={i} className="border-b last:border-0">
                    <td colSpan={5} className="px-4 py-4">
                      <div className="h-5 animate-pulse rounded bg-muted" />
                    </td>
                  </tr>
                ))}
            </tbody>
          </table>
        </div>
      )}

      {data && data.total > PAGE_SIZE && (
        <nav aria-label="Pages" className="flex items-center justify-end gap-3 text-sm">
          <span className="text-muted-foreground">
            {page * PAGE_SIZE + 1}–{Math.min((page + 1) * PAGE_SIZE, data.total)} of {data.total}
          </span>
          <Button
            variant="outline"
            size="icon"
            aria-label="Previous page"
            disabled={page === 0}
            onClick={() => setPage((p) => p - 1)}
          >
            <ChevronLeft strokeWidth={1.75} aria-hidden />
          </Button>
          <Button
            variant="outline"
            size="icon"
            aria-label="Next page"
            disabled={page + 1 >= pages}
            onClick={() => setPage((p) => p + 1)}
          >
            <ChevronRight strokeWidth={1.75} aria-hidden />
          </Button>
        </nav>
      )}
    </div>
  );
}

function ReprocessButton({ id }: { id: string }) {
  const reprocess = useReprocess();
  return (
    <Button
      variant="outline"
      className="h-8 rounded-[10px]"
      disabled={reprocess.isPending}
      onClick={() =>
        reprocess.mutate(
          { id },
          {
            onSuccess: () => toast.success("Sent for processing again"),
            onError: (error) =>
              toast.error(error instanceof ApiError ? error.message : "Could not reprocess"),
          },
        )
      }
    >
      <RotateCcw strokeWidth={1.75} aria-hidden />
      Retry
    </Button>
  );
}
