"use client";

import { ArrowLeft, CircleAlert, Info, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";

import { DeleteDocumentButton } from "@/components/documents/delete-document-button";
import { StatusBadge } from "@/components/documents/status-badge";
import { Progress } from "@/components/ui/progress";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError, type InvoiceOut, type IssueOut } from "@/lib/api";
import { hasRole } from "@/lib/auth";
import { countOf, formatBytes, formatDate, formatDateTime, formatMoney } from "@/lib/format";
import {
  isActive,
  useDocument,
  useDocumentEvents,
  useDocumentResults,
  useSession,
} from "@/lib/queries";
import { cn } from "@/lib/utils";

/** Status, invoices with their open issues, and the processing timeline. Each invoice
 *  opens in the review screen (/invoices/[id]): page preview, evidence, corrections. */
export function DocumentView() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const session = useSession();
  const canDelete = hasRole(session, "reviewer");
  const [deleted, setDeleted] = useState(false);
  const documentQuery = useDocument(deleted ? null : id);
  const document = documentQuery.data;
  const results = useDocumentResults(id, deleted ? undefined : document);
  const events = useDocumentEvents(id, deleted ? undefined : document);

  if (deleted) return <Skeleton className="h-40 rounded-3xl" />;
  if (documentQuery.isError) {
    const notFound = documentQuery.error instanceof ApiError && documentQuery.error.status === 404;
    return (
      <p role="alert" className="rounded-3xl bg-danger-soft px-5 py-4 text-danger">
        {notFound ? "This document does not exist." : "The document could not be loaded."}
      </p>
    );
  }
  if (!document) return <Skeleton className="h-40 rounded-3xl" />;

  return (
    <div className="space-y-10">
      <Link
        href="/documents"
        className="group inline-flex items-center gap-1.5 text-sm font-medium text-muted-foreground transition-colors hover:text-foreground"
      >
        <ArrowLeft
          className="size-4 transition-[translate] duration-500 ease-snap group-hover:-translate-x-[3px]"
          strokeWidth={1.75}
          aria-hidden
        />
        All documents
      </Link>

      <div className="surface p-6 sm:p-8">
        <div className="flex flex-wrap items-start gap-4">
          <div className="min-w-0 flex-1 space-y-2">
            <h2 className="truncate text-2xl font-semibold tracking-[-0.03em] sm:text-3xl">
              {document.original_filename}
            </h2>
            <p className="font-mono text-[0.6875rem] tracking-wide text-muted-foreground uppercase">
              {document.file_type} · {formatBytes(document.size_bytes)}
              {document.page_count ? ` · ${countOf(document.page_count, "page")}` : ""} · uploaded{" "}
              {formatDateTime(document.created_at)}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <StatusBadge status={document.status} />
            {canDelete && (
              <DeleteDocumentButton
                document={document}
                onDeleted={() => {
                  setDeleted(true);
                  router.push("/documents");
                }}
              />
            )}
          </div>
        </div>
        {isActive(document.status) && (
          <div className="mt-6 space-y-2">
            <Progress value={document.progress} aria-label="Processing progress" />
            <p className="font-mono text-xs text-muted-foreground tabular-nums">
              {document.pages_done} of {document.page_count ?? "?"} pages read
            </p>
          </div>
        )}
        {document.status === "failed" && (
          <p className="mt-6 rounded-2xl bg-danger-soft px-4 py-3 text-sm text-danger">
            <strong>{document.error_code}</strong>: {document.error_message}
          </p>
        )}
      </div>

      {!isActive(document.status) && document.status !== "failed" && (
        <section className="space-y-4">
          <h2 className="flex items-baseline gap-3 text-2xl font-semibold tracking-[-0.03em]">
            Invoices
            <span className="font-mono text-sm font-normal text-muted-foreground tabular-nums">
              {String(document.invoice_count).padStart(2, "0")}
            </span>
          </h2>
          {results.data?.length === 0 && (
            <p className="surface px-6 py-10 text-muted-foreground">
              No invoice was found in this document.
            </p>
          )}
          {results.data?.map((invoice) => <InvoiceCard key={invoice.id} invoice={invoice} />)}
        </section>
      )}

      <section className="space-y-4">
        <h2 className="text-2xl font-semibold tracking-[-0.03em]">Processing history</h2>
        <ol className="surface space-y-3 p-6 sm:p-7">
          {events.data?.map((event) => (
            <li key={event.id} className="relative ps-5 text-sm">
              <span
                aria-hidden
                className={cn(
                  "absolute top-[0.45rem] left-0 size-1.5 rounded-full bg-line-strong",
                  event.level === "error" && "bg-danger",
                  event.level === "warn" && "bg-warning",
                )}
              />
              <span
                className={cn(
                  "font-medium",
                  event.level === "error" && "text-danger",
                  event.level === "warn" && "text-warning",
                )}
              >
                {event.message}
              </span>{" "}
              <span className="font-mono text-xs text-muted-foreground">
                {event.stage} · {formatDateTime(event.created_at)}
              </span>
            </li>
          ))}
        </ol>
      </section>
    </div>
  );
}

const FIELDS: { key: keyof InvoiceOut; label: string; money?: boolean }[] = [
  { key: "invoice_number", label: "Number" },
  { key: "invoice_date", label: "Date" },
  { key: "supplier_name", label: "Supplier" },
  { key: "customer_name", label: "Customer" },
  { key: "subtotal", label: "Subtotal", money: true },
  { key: "tax", label: "Tax", money: true },
  { key: "total", label: "Total", money: true },
];

function InvoiceCard({ invoice }: { invoice: InvoiceOut }) {
  const open = invoice.issues.filter((issue) => !issue.resolved);
  return (
    <article className="surface p-6 sm:p-7">
      <header className="mb-6 flex flex-wrap items-center gap-3">
        <h3 className="text-lg font-semibold tracking-[-0.02em]">
          Invoice {invoice.seq}
          {invoice.page_start &&
            ` · page${invoice.page_end !== invoice.page_start ? "s" : ""} ${invoice.page_start}${
              invoice.page_end !== invoice.page_start ? `–${invoice.page_end}` : ""
            }`}
          {invoice.source_sheet && ` · ${invoice.source_sheet}, row ${invoice.source_row}`}
        </h3>
        <span
          className={cn(
            "rounded-full px-3 py-1 text-xs font-medium capitalize",
            invoice.status === "needs_review"
              ? "bg-warning-soft text-warning"
              : invoice.status === "rejected"
                ? "bg-danger-soft text-danger"
                : "bg-success-soft text-success",
          )}
        >
          {invoice.status.replace("_", " ")}
        </span>
        <Link
          href={`/invoices/${invoice.id}`}
          data-press=""
          className="ms-auto inline-flex h-9 items-center rounded-full bg-primary px-4 text-sm font-medium text-primary-foreground transition-colors hover:bg-primary/85"
        >
          {invoice.status === "needs_review" ? "Review" : "Open"}
        </Link>
      </header>
      <dl className="grid gap-x-8 gap-y-5 sm:grid-cols-2 lg:grid-cols-4">
        {FIELDS.map(({ key, label, money }) => {
          const value = invoice[key] as string | null;
          return (
            <div key={key}>
              <dt className="eyebrow">{label}</dt>
              <dd
                className={cn(
                  "mt-1.5 font-medium tabular-nums",
                  value === null && "font-normal text-ink-faint italic",
                )}
              >
                {value === null
                  ? "not found"
                  : money
                    ? formatMoney(value, invoice.currency)
                    : key === "invoice_date"
                      ? formatDate(value)
                      : value}
              </dd>
            </div>
          );
        })}
      </dl>
      {open.length > 0 && (
        <ul className="mt-6 space-y-2">
          {open.map((issue) => (
            <IssueLine key={issue.id} issue={issue} />
          ))}
        </ul>
      )}
    </article>
  );
}

const SEVERITY = {
  error: { icon: CircleAlert, className: "bg-danger-soft text-danger" },
  warning: { icon: TriangleAlert, className: "bg-warning-soft text-warning" },
  info: { icon: Info, className: "bg-info-soft text-info" },
} as const;

function IssueLine({ issue }: { issue: IssueOut }) {
  const { icon: Icon, className } = SEVERITY[issue.severity];
  return (
    <li className={cn("flex items-start gap-2.5 rounded-2xl px-4 py-2.5 text-sm", className)}>
      <Icon className="mt-0.5 size-4 shrink-0" strokeWidth={1.75} aria-hidden />
      <span>
        <strong className="font-medium">{issue.field ?? "invoice"}</strong>: {issue.message}
        {issue.expected && ` (expected ${issue.expected}, found ${issue.actual ?? "nothing"})`}
      </span>
    </li>
  );
}
