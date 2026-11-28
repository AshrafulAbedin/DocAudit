"use client";

import { ArrowLeft, CircleAlert, Info, TriangleAlert } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";

import { StatusBadge } from "@/components/documents/status-badge";
import { Progress } from "@/components/ui/progress";
import { ApiError, type InvoiceOut, type IssueOut } from "@/lib/api";
import { countOf, formatBytes, formatDate, formatDateTime, formatMoney } from "@/lib/format";
import { isActive, useDocument, useDocumentEvents, useDocumentResults } from "@/lib/queries";
import { cn } from "@/lib/utils";

/** Status, invoices with their open issues, and the processing timeline. Each invoice
 *  opens in the review screen (/invoices/[id]): page preview, evidence, corrections. */
export function DocumentView() {
  const { id } = useParams<{ id: string }>();
  const documentQuery = useDocument(id);
  const document = documentQuery.data;
  const results = useDocumentResults(id, document);
  const events = useDocumentEvents(id, document);

  if (documentQuery.isError) {
    const notFound = documentQuery.error instanceof ApiError && documentQuery.error.status === 404;
    return (
      <p role="alert" className="rounded-xl bg-danger-soft px-4 py-3 text-danger">
        {notFound ? "This document does not exist." : "The document could not be loaded."}
      </p>
    );
  }
  if (!document) return <div className="h-40 animate-pulse rounded-2xl bg-muted" />;

  return (
    <div className="space-y-8">
      <Link
        href="/documents"
        className="inline-flex items-center gap-1 text-sm font-semibold text-brand-text hover:underline"
      >
        <ArrowLeft className="size-4" strokeWidth={1.75} aria-hidden />
        All documents
      </Link>

      <div className="rounded-2xl border bg-card p-6 shadow-xs">
        <div className="flex flex-wrap items-start gap-4">
          <div className="min-w-0 flex-1">
            <h2 className="truncate text-xl font-bold text-heading">{document.original_filename}</h2>
            <p className="text-sm text-muted-foreground uppercase">
              {document.file_type} · {formatBytes(document.size_bytes)}
              {document.page_count ? ` · ${countOf(document.page_count, "page")}` : ""} · uploaded{" "}
              {formatDateTime(document.created_at)}
            </p>
          </div>
          <StatusBadge status={document.status} />
        </div>
        {isActive(document.status) && (
          <div className="mt-4 space-y-1">
            <Progress value={document.progress} aria-label="Processing progress" />
            <p className="text-xs text-muted-foreground">
              {document.pages_done} of {document.page_count ?? "?"} pages read
            </p>
          </div>
        )}
        {document.status === "failed" && (
          <p className="mt-4 rounded-[10px] bg-danger-soft px-3 py-2 text-sm text-danger">
            <strong>{document.error_code}</strong>: {document.error_message}
          </p>
        )}
      </div>

      {!isActive(document.status) && document.status !== "failed" && (
        <section className="space-y-3">
          <h2 className="text-lg font-bold text-heading">
            Invoices <span className="text-muted-foreground">({document.invoice_count})</span>
          </h2>
          {results.data?.length === 0 && (
            <p className="text-muted-foreground">No invoice was found in this document.</p>
          )}
          {results.data?.map((invoice) => <InvoiceCard key={invoice.id} invoice={invoice} />)}
        </section>
      )}

      <section className="space-y-3">
        <h2 className="text-lg font-bold text-heading">Processing history</h2>
        <ol className="space-y-2 border-s ps-4">
          {events.data?.map((event) => (
            <li key={event.id} className="text-sm">
              <span
                className={cn(
                  "font-semibold",
                  event.level === "error" && "text-danger",
                  event.level === "warn" && "text-warning",
                )}
              >
                {event.message}
              </span>{" "}
              <span className="text-muted-foreground">
                · {event.stage} · {formatDateTime(event.created_at)}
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
    <article className="rounded-2xl border bg-card p-5 shadow-xs">
      <header className="mb-4 flex flex-wrap items-center gap-3">
        <h3 className="font-bold text-heading">
          Invoice {invoice.seq}
          {invoice.page_start &&
            ` · page${invoice.page_end !== invoice.page_start ? "s" : ""} ${invoice.page_start}${
              invoice.page_end !== invoice.page_start ? `–${invoice.page_end}` : ""
            }`}
          {invoice.source_sheet && ` · ${invoice.source_sheet}, row ${invoice.source_row}`}
        </h3>
        <span
          className={cn(
            "rounded-full px-2.5 py-0.5 text-xs font-semibold",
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
          className="ms-auto inline-flex h-8 items-center rounded-[10px] bg-brand px-3 text-sm font-semibold text-on-brand hover:bg-brand-hover"
        >
          {invoice.status === "needs_review" ? "Review" : "Open"}
        </Link>
      </header>
      <dl className="grid gap-x-6 gap-y-3 sm:grid-cols-2 lg:grid-cols-4">
        {FIELDS.map(({ key, label, money }) => {
          const value = invoice[key] as string | null;
          return (
            <div key={key}>
              <dt className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
                {label}
              </dt>
              <dd className={cn("font-medium", value === null && "text-muted-foreground")}>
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
        <ul className="mt-4 space-y-1.5">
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
    <li className={cn("flex items-start gap-2 rounded-[10px] px-3 py-1.5 text-sm", className)}>
      <Icon className="mt-0.5 size-4 shrink-0" strokeWidth={1.75} aria-hidden />
      <span>
        <strong>{issue.field ?? "invoice"}</strong>: {issue.message}
        {issue.expected && ` (expected ${issue.expected}, found ${issue.actual ?? "nothing"})`}
      </span>
    </li>
  );
}
