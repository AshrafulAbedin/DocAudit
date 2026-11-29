"use client";

import { ChevronLeft, ChevronRight, RefreshCw, RotateCcw } from "lucide-react";
import Link from "next/link";
import { useDeferredValue, useState } from "react";
import { toast } from "sonner";

import { DeleteDocumentButton } from "@/components/documents/delete-document-button";
import { StatusBadge } from "@/components/documents/status-badge";
import { Button } from "@/components/ui/button";
import { NativeSelect, SearchInput } from "@/components/ui/field";
import { Progress } from "@/components/ui/progress";
import { Segmented } from "@/components/ui/segmented";
import { Skeleton } from "@/components/ui/skeleton";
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
  const canEdit = hasRole(session, "reviewer");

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

  const filtered = filter !== "all" || fileType !== "" || q.length > 0;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-2.5">
        <Segmented
          kind="toggle"
          label="Status"
          options={FILTERS.map((f) => ({ value: f.key, label: f.label }))}
          value={filter}
          onChange={(key) => choose(() => setFilter(key))}
        />
        <NativeSelect
          aria-label="File type"
          value={fileType}
          onChange={(e) => choose(() => setFileType(e.target.value as FileType | ""))}
          className="rounded-full"
        >
          {TYPES.map((t) => (
            <option key={t.label} value={t.value}>
              {t.label}
            </option>
          ))}
        </NativeSelect>
        <div className="flex w-full items-center gap-2 sm:ms-auto sm:w-auto">
          <SearchInput
            aria-label="Search file names"
            placeholder="File name"
            value={text}
            onChange={(e) => choose(() => setText(e.target.value))}
            wrapperClassName="flex-1 sm:w-60 sm:flex-none"
            className="rounded-full"
          />
          <Button
            variant="outline"
            size="icon"
            aria-label="Refresh"
            onClick={() => void query.refetch()}
            disabled={query.isFetching}
          >
            <RefreshCw className={cn(query.isFetching && "animate-spin")} strokeWidth={1.75} aria-hidden />
          </Button>
        </div>
      </div>

      {query.isError ? (
        <p role="alert" className="rounded-3xl bg-danger-soft px-5 py-4 text-danger">
          {query.error instanceof ApiError ? query.error.message : "The list could not be loaded."}
        </p>
      ) : data && data.items.length === 0 ? (
        <EmptyState filtered={filtered} />
      ) : (
        <div className="surface overflow-hidden">
          <div aria-hidden className={cn("eyebrow hidden gap-4 border-b px-6 py-3.5 md:grid", COLUMNS)}>
            <span>File</span>
            <span>Status</span>
            <span className="text-right">Invoices</span>
            <span>Uploaded</span>
            <span />
          </div>
          <ul className="divide-y">
            {data?.items.map((doc) => (
              <li
                key={doc.id}
                className={cn(
                  "grid gap-3 px-5 py-4 transition-colors hover:bg-surface-hover sm:px-6 md:items-center md:gap-4",
                  COLUMNS,
                )}
              >
                <div className="min-w-0">
                  <Link
                    href={`/documents/${doc.id}`}
                    className="block truncate font-medium underline decoration-transparent underline-offset-4 transition-colors hover:decoration-line-strong"
                  >
                    {doc.original_filename}
                  </Link>
                  <span className="font-mono text-[0.6875rem] tracking-wide text-muted-foreground uppercase">
                    {doc.file_type} · {formatBytes(doc.size_bytes)}
                    {doc.page_count ? ` · ${countOf(doc.page_count, "page")}` : ""}
                  </span>
                </div>
                <div className="flex flex-col gap-1.5">
                  <StatusBadge status={doc.status} />
                  {isActive(doc.status) && <Progress value={doc.progress} aria-label="Progress" />}
                  {doc.status === "failed" && (
                    <span
                      className="truncate font-mono text-[0.6875rem] text-danger"
                      title={doc.error_message ?? ""}
                    >
                      {doc.error_code}
                    </span>
                  )}
                </div>
                <p className="text-sm tabular-nums md:text-right">
                  <span className="text-muted-foreground md:hidden">Invoices: </span>
                  {doc.invoice_count}
                  {doc.needs_review_count > 0 && (
                    <span className="ms-1 text-warning">({doc.needs_review_count} to review)</span>
                  )}
                </p>
                <p className="text-sm whitespace-nowrap text-muted-foreground">
                  {formatDateTime(doc.created_at)}
                </p>
                <div className="flex items-center gap-1 md:justify-end">
                  {doc.status === "failed" && canEdit && <ReprocessButton id={doc.id} />}
                  {canEdit && <DeleteDocumentButton document={doc} compact />}
                </div>
              </li>
            ))}
            {!data &&
              Array.from({ length: 5 }, (_, i) => (
                <li key={i} className="px-6 py-4">
                  <Skeleton className="h-10 rounded-xl" />
                </li>
              ))}
          </ul>
        </div>
      )}

      {data && data.total > PAGE_SIZE && (
        <nav aria-label="Pages" className="flex items-center justify-end gap-2 text-sm">
          <span className="me-2 font-mono text-xs text-muted-foreground tabular-nums">
            {page * PAGE_SIZE + 1}–{Math.min((page + 1) * PAGE_SIZE, data.total)} of {data.total}
          </span>
          <Button
            variant="outline"
            size="icon-sm"
            aria-label="Previous page"
            disabled={page === 0}
            onClick={() => setPage((p) => p - 1)}
          >
            <ChevronLeft strokeWidth={1.75} aria-hidden />
          </Button>
          <Button
            variant="outline"
            size="icon-sm"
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

const COLUMNS = "md:grid-cols-[minmax(0,1fr)_11rem_8rem_10.5rem_6rem]";

function EmptyState({ filtered }: { filtered: boolean }) {
  return (
    <div className="surface flex flex-col items-start gap-5 px-7 py-14 sm:px-10 sm:py-16">
      <p className="eyebrow">{filtered ? "No matches" : "Nothing here yet"}</p>
      <p className="display max-w-lg text-3xl sm:text-4xl">
        {filtered ? "No documents match these filters." : "Your first upload lands here."}
      </p>
      <p className="max-w-md leading-relaxed text-muted-foreground">
        {filtered
          ? "Try another status or file type, or clear the search."
          : "Every file you upload is listed with its progress through the pipeline."}
      </p>
      {!filtered && (
        <Button asChild>
          <Link href="/overview">Upload documents</Link>
        </Button>
      )}
    </div>
  );
}

function ReprocessButton({ id }: { id: string }) {
  const reprocess = useReprocess();
  return (
    <Button
      variant="outline"
      size="xs"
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
