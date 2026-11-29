"use client";

import {
  ArrowLeft,
  Ban,
  Check,
  CircleAlert,
  History,
  Info,
  LoaderCircle,
  Quote,
  Save,
  TriangleAlert,
} from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useMemo, useState } from "react";
import { toast } from "sonner";

import { PageViewer, type Highlight } from "@/components/review/page-viewer";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError, type InvoiceChanges, type InvoiceOut, type IssueOut } from "@/lib/api";
import { hasRole } from "@/lib/auth";
import { formatDate, formatDateInput, formatDateTime, parseDateInput } from "@/lib/format";
import { fxReviewed, fxSaved } from "@/lib/fx";
import {
  useCorrectInvoice,
  useCorrections,
  useInvoice,
  useResolveIssue,
  useSession,
} from "@/lib/queries";
import { cn } from "@/lib/utils";

type Kind = "text" | "date" | "money" | "currency";
const HEADER: { path: keyof InvoiceOut & string; label: string; kind: Kind }[] = [
  { path: "invoice_number", label: "Invoice number", kind: "text" },
  { path: "invoice_date", label: "Invoice date", kind: "date" },
  { path: "supplier_name", label: "Supplier", kind: "text" },
  { path: "customer_name", label: "Customer", kind: "text" },
  { path: "currency", label: "Currency", kind: "currency" },
  { path: "subtotal", label: "Subtotal", kind: "money" },
  { path: "tax", label: "Tax", kind: "money" },
  { path: "discount", label: "Discount", kind: "money" },
  { path: "shipping", label: "Shipping", kind: "money" },
  { path: "total", label: "Total", kind: "money" },
];
// A delivery challan names its parties differently (and has no prices to expect).
const CHALLAN_LABELS: Partial<Record<string, string>> = {
  invoice_number: "Challan number",
  invoice_date: "Challan date",
  supplier_name: "Sender",
  customer_name: "Receiver",
};
// `width`: the description gets the room; numbers need only their digits.
const LINE_COLUMNS = [
  { key: "description", label: "Description", kind: "text", width: "w-[44%]" },
  { key: "quantity", label: "Qty", kind: "money", width: "w-[12%]" },
  { key: "unit_price", label: "Unit price", kind: "money", width: "w-[20%]" },
  { key: "amount", label: "Amount", kind: "money", width: "w-[20%]" },
] as const;

/** Unit prices come back without trailing zeros ("85"); show them like amounts ("85.00"). */
export function priceText(value: string | null): string {
  if (value === null) return "";
  const match = /^(-?\d+)(?:\.(\d*))?$/.exec(value);
  if (!match) return value;
  const decimals = match[2] ?? "";
  return decimals.length >= 2 ? value : `${match[1]}.${decimals.padEnd(2, "0")}`;
}

const SEVERITY = {
  error: { icon: CircleAlert, tone: "text-danger", soft: "bg-danger-soft", rank: 0 },
  warning: { icon: TriangleAlert, tone: "text-warning", soft: "bg-warning-soft", rank: 1 },
  info: { icon: Info, tone: "text-info", soft: "bg-info-soft", rank: 2 },
} as const;

const lineKey = (lineNo: number, column: string) => `line_items[${lineNo - 1}].${column}`;

export function InvoiceReview() {
  const { id } = useParams<{ id: string }>();
  const query = useInvoice(id);
  if (query.isError) {
    const notFound = query.error instanceof ApiError && query.error.status === 404;
    return (
      <p role="alert" className="rounded-3xl bg-danger-soft px-5 py-4 text-danger">
        {notFound ? "This invoice does not exist." : "The invoice could not be loaded."}
      </p>
    );
  }
  if (!query.data) {
    return (
      <div className="grid gap-6 lg:grid-cols-2" aria-hidden>
        <Skeleton className="h-[70vh] rounded-3xl" />
        <div className="space-y-6">
          <Skeleton className="h-40 rounded-3xl" />
          <Skeleton className="h-96 rounded-3xl" />
        </div>
      </div>
    );
  }
  // A new version (saved by anyone) starts a fresh form from the saved values.
  return <Workspace key={query.data.version} invoice={query.data} refetch={() => void query.refetch()} />;
}

function Workspace({ invoice, refetch }: { invoice: InvoiceOut; refetch: () => void }) {
  const session = useSession();
  const canEdit = hasRole(session, "reviewer");
  const isChallan = invoice.document_kind === "delivery_challan";
  const labelOf = (field: { path: string; label: string }) =>
    (isChallan && CHALLAN_LABELS[field.path]) || field.label;
  const pages = useMemo(() => {
    const start = invoice.page_start ?? 1;
    const end = invoice.page_end ?? start;
    return Array.from({ length: end - start + 1 }, (_, i) => start + i);
  }, [invoice.page_start, invoice.page_end]);
  const [page, setPage] = useState(pages[0]);
  const [highlight, setHighlight] = useState<Highlight | null>(null);

  const initial = useMemo(() => {
    const values: Record<string, string> = {};
    for (const field of HEADER) {
      const raw = (invoice[field.path] as string | null) ?? null;
      values[field.path] = field.kind === "date" ? formatDateInput(raw) : (raw ?? "");
    }
    for (const line of invoice.line_items) {
      for (const column of LINE_COLUMNS) {
        const raw = (line[column.key] as string | null) ?? null;
        values[lineKey(line.line_no, column.key)] =
          column.key === "unit_price" ? priceText(raw) : (raw ?? "");
      }
    }
    return values;
  }, [invoice]);
  const [drafts, setDrafts] = useState(initial);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [reason, setReason] = useState("");
  const correct = useCorrectInvoice();

  const openIssues = invoice.issues.filter((issue) => !issue.resolved);
  const issuesByField = new Map<string, IssueOut[]>();
  for (const issue of openIssues) {
    if (issue.field) issuesByField.set(issue.field, [...(issuesByField.get(issue.field) ?? []), issue]);
  }

  const changes: InvoiceChanges = {};
  for (const [path, value] of Object.entries(drafts)) {
    if (value !== initial[path]) {
      const trimmed = value.trim();
      if (trimmed === "") {
        changes[path] = null;
      } else if (path === "invoice_date") {
        changes[path] = parseDateInput(trimmed) ?? trimmed;
      } else {
        changes[path] = trimmed;
      }
    }
  }
  const changed = Object.keys(changes).length;

  function showEvidence(evidence: unknown) {
    const e = evidence as { page?: number; start?: number; end?: number; quote?: string } | null;
    if (!e?.page) return;
    setPage(e.page);
    setHighlight({ page: e.page, start: e.start ?? null, end: e.end ?? null, quote: e.quote ?? "" });
  }

  /** `button`: where the success effect plays (the one that was pressed). */
  function save(status?: "reviewed" | "rejected", button?: HTMLElement) {
    setErrors({});
    correct.mutate(
      { id: invoice.id, version: invoice.version, changes, reason: reason || null, status },
      {
        onSuccess: (saved) => {
          toast.success(
            status === "rejected"
              ? "Invoice rejected"
              : saved.status === "reviewed"
                ? "Saved: nothing left to review"
                : "Saved; some checks still need a look",
          );
          if (status === "rejected") return;
          if (saved.status === "reviewed") fxReviewed(button);
          else fxSaved(button);
        },
        onError: (error) => {
          if (!(error instanceof ApiError)) return void toast.error("Could not save");
          if (error.code === "VERSION_CONFLICT") {
            toast.error("Someone else saved this invoice meanwhile. The latest version is shown; make your change again.");
            refetch();
          } else if (error.code === "INVALID_FIELD" && error.details.fields) {
            setErrors(error.details.fields as Record<string, string>);
            toast.error("Some values can't be used; see the highlighted fields");
          } else {
            toast.error(error.message);
          }
        },
      },
    );
  }

  return (
    <div className="space-y-8">
      <div className="flex flex-wrap items-center gap-3">
        <Link
          href={`/documents/${invoice.document_id}`}
          className="group me-2 inline-flex items-center gap-1.5 text-sm font-medium text-muted-foreground transition-colors hover:text-foreground"
        >
          <ArrowLeft
            className="size-4 transition-[translate] duration-500 ease-snap group-hover:-translate-x-[3px]"
            strokeWidth={1.75}
            aria-hidden
          />
          Document
        </Link>
        <InvoiceStatusPill status={invoice.status} />
        {isChallan && (
          <span className="rounded-full bg-marker-soft px-3 py-1 text-xs font-medium">
            Delivery challan
          </span>
        )}
        <span className="font-mono text-[0.6875rem] tracking-wide text-muted-foreground">
          version {invoice.version} · {invoice.extraction_method}
          {invoice.prompt_version && ` · ${invoice.prompt_version}`}
        </span>
      </div>

      <h1 className="display text-4xl sm:text-5xl">
        {invoice.invoice_number ?? (isChallan ? "Challan" : "Invoice")}{" "}
        <span className="text-muted-foreground">
          {invoice.supplier_name ? `· ${invoice.supplier_name}` : ""}
        </span>
      </h1>

      <div className="grid grid-cols-[minmax(0,1fr)] gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.05fr)]">
        <div className="lg:sticky lg:top-24 lg:h-[calc(100vh-7.5rem)]">
          <PageViewer
            documentId={invoice.document_id}
            pages={pages}
            page={page}
            onPage={(next) => {
              setPage(next);
              setHighlight(null);
            }}
            highlight={highlight}
          />
          {highlight && (
            <p className="animate-rise mt-3 rounded-2xl bg-marker-soft px-4 py-2.5 text-sm">
              <span className="eyebrow me-2">Evidence</span>
              <q className="font-medium">{highlight.quote}</q>
            </p>
          )}
        </div>

        <div className="space-y-6">
          <IssuesPanel invoice={invoice} canEdit={canEdit} />

          <section className="surface p-6 sm:p-7">
            <h2 className="mb-6 text-xl font-semibold tracking-[-0.03em]">Fields</h2>
            <div className="grid gap-x-5 gap-y-6 sm:grid-cols-2">
              {HEADER.map((field) => {
                const fieldIssues = issuesByField.get(field.path) ?? [];
                const worst = fieldIssues.sort(
                  (a, b) => SEVERITY[a.severity].rank - SEVERITY[b.severity].rank,
                )[0];
                const raw = invoice.raw_values[field.path] as string | undefined;
                const confidence = invoice.field_confidence[field.path] as number | undefined;
                const evidence = invoice.evidence[field.path];
                return (
                  <div key={field.path} className="space-y-2">
                    <div className="flex items-center gap-2">
                      <label htmlFor={`f-${field.path}`} className="text-sm font-medium">
                        {labelOf(field)}
                      </label>
                      {confidence !== undefined && (
                        <span
                          className={cn(
                            "rounded-full px-2 py-0.5 font-mono text-[0.625rem] tabular-nums",
                            confidence < 0.7 ? "bg-warning-soft text-warning" : "bg-muted text-muted-foreground",
                          )}
                          title="Extraction confidence"
                        >
                          {Math.round(confidence * 100)}%
                        </span>
                      )}
                      <button
                        type="button"
                        disabled={!evidence}
                        onClick={() => showEvidence(evidence)}
                        data-press=""
                        className="ms-auto inline-flex h-7 items-center gap-1 rounded-full px-2.5 text-xs font-medium transition-colors hover:bg-marker-soft disabled:pointer-events-none disabled:text-ink-faint"
                        aria-label={`Show where ${labelOf(field).toLowerCase()} was found`}
                      >
                        <Quote className="size-3.5" strokeWidth={1.75} aria-hidden />
                        {evidence ? "Evidence" : "No evidence"}
                      </button>
                    </div>
                    <input
                      id={`f-${field.path}`}
                      type="text"
                      inputMode={
                        field.kind === "money"
                          ? "decimal"
                          : field.kind === "date"
                            ? "numeric"
                            : undefined
                      }
                      readOnly={!canEdit}
                      value={drafts[field.path]}
                      placeholder={field.kind === "date" ? "DD-MM-YYYY" : "not found"}
                      aria-invalid={errors[field.path] ? true : undefined}
                      aria-describedby={errors[field.path] ? `e-${field.path}` : undefined}
                      onChange={(e) => setDrafts((d) => ({ ...d, [field.path]: e.target.value }))}
                      className={cn(
                        "field text-sm",
                        drafts[field.path] !== initial[field.path] && "border-foreground/50 bg-marker-soft",
                        worst && `border-l-4 ${worst.severity === "error" ? "border-l-danger" : "border-l-warning"}`,
                        errors[field.path] && "border-danger",
                      )}
                    />
                    {errors[field.path] && (
                      <p id={`e-${field.path}`} className="text-xs text-danger">
                        Use {errors[field.path].replace(/^expected /, "")}
                      </p>
                    )}
                    {raw !== undefined && raw !== initial[field.path] && (
                      <p className="text-xs text-muted-foreground">
                        Printed: <span className="font-mono text-foreground">{raw}</span>
                      </p>
                    )}
                    {fieldIssues.map((issue) => (
                      <p key={issue.id} className={cn("text-xs", SEVERITY[issue.severity].tone)}>
                        {issue.message}
                      </p>
                    ))}
                  </div>
                );
              })}
            </div>
          </section>

          {invoice.line_items.length > 0 && (
            <section className="surface p-6 sm:p-7">
              <h2 className="mb-6 text-xl font-semibold tracking-[-0.03em]">Line items</h2>
              <div className="relative overflow-x-auto">
                <table className="w-full min-w-[34rem] table-fixed text-sm">
                  <thead className="text-left">
                    <tr className="eyebrow">
                      {LINE_COLUMNS.map((c) => (
                        <th
                          key={c.key}
                          className={cn(
                            "pb-3 font-medium",
                            c.width,
                            c.kind === "money" && "pe-4 text-right",
                          )}
                        >
                          {c.label}
                        </th>
                      ))}
                      <th className="w-10 pb-2">
                        <span className="sr-only">Evidence</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {invoice.line_items.map((line) => (
                      <tr key={line.line_no} className="border-t border-border/70">
                        {LINE_COLUMNS.map((column) => {
                          const path = lineKey(line.line_no, column.key);
                          const problem = issuesByField.get(path)?.[0];
                          return (
                            <td key={column.key} className="py-2 pe-2 align-top">
                              <input
                                aria-label={`Line ${line.line_no} ${column.label}`}
                                readOnly={!canEdit}
                                inputMode={column.kind === "money" ? "decimal" : undefined}
                                value={drafts[path]}
                                title={problem?.message}
                                onChange={(e) => setDrafts((d) => ({ ...d, [path]: e.target.value }))}
                                className={cn(
                                  "field h-10 rounded-xl px-2.5 text-sm",
                                  column.kind === "money" && "text-right tabular-nums",
                                  drafts[path] !== initial[path] && "border-foreground/50 bg-marker-soft",
                                  problem && (problem.severity === "error" ? "border-danger" : "border-warning"),
                                  errors[path] && "border-danger",
                                )}
                              />
                            </td>
                          );
                        })}
                        <td className="py-2 align-top">
                          <Button
                            variant="ghost"
                            size="icon-sm"
                            disabled={!line.evidence}
                            aria-label={`Show line ${line.line_no} in the document`}
                            onClick={() => showEvidence(line.evidence)}
                          >
                            <Quote strokeWidth={1.75} aria-hidden />
                          </Button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          {invoice.warnings.length > 0 && (
            <section className="rounded-3xl bg-info-soft p-6 text-sm text-info">
              <h2 className="mb-2 font-medium">Notes from extraction</h2>
              <ul className="list-disc space-y-0.5 ps-5">
                {invoice.warnings.map((w) => (
                  <li key={w}>{w}</li>
                ))}
              </ul>
            </section>
          )}

          {canEdit && (
            <section className="sticky bottom-4 z-10 space-y-3 rounded-3xl border bg-card/90 p-4 shadow-md backdrop-blur-xl sm:p-5">
              <label htmlFor="reason" className="sr-only">
                Reason for the change
              </label>
              <input
                id="reason"
                placeholder="Reason (optional, kept in the history)"
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                maxLength={2000}
                className="field rounded-full text-sm"
              />
              <div className="flex flex-wrap gap-2">
                <Button
                  onClick={(event) => save(undefined, event.currentTarget)}
                  disabled={correct.isPending || changed === 0}
                >
                  {correct.isPending ? (
                    <LoaderCircle className="animate-spin" strokeWidth={1.75} aria-hidden />
                  ) : (
                    <Save strokeWidth={1.75} aria-hidden />
                  )}
                  Save {changed > 0 ? `${changed} change${changed === 1 ? "" : "s"}` : ""}
                </Button>
                <Button
                  variant="outline"
                  onClick={(event) => save("reviewed", event.currentTarget)}
                  disabled={correct.isPending || invoice.status === "reviewed"}
                >
                  <Check strokeWidth={1.75} aria-hidden />
                  {changed > 0 ? "Save & mark reviewed" : "Mark reviewed"}
                </Button>
                <Button
                  variant="ghost"
                  onClick={() => save("rejected")}
                  disabled={correct.isPending || invoice.status === "rejected"}
                  className="ms-auto text-danger hover:bg-danger-soft hover:text-danger"
                >
                  <Ban strokeWidth={1.75} aria-hidden />
                  Reject
                </Button>
              </div>
            </section>
          )}

          <HistoryPanel invoiceId={invoice.id} myId={session?.user.id} />
        </div>
      </div>
    </div>
  );
}

export function InvoiceStatusPill({ status }: { status: InvoiceOut["status"] }) {
  const style = {
    ok: "bg-success-soft text-success",
    reviewed: "bg-success-soft text-success",
    needs_review: "bg-warning-soft text-warning",
    rejected: "bg-danger-soft text-danger",
  }[status];
  return (
    <span className={cn("rounded-full px-3 py-1 text-xs font-medium capitalize", style)}>
      {status.replace("_", " ")}
    </span>
  );
}

/** "supplier_name" → "Supplier" (or "Sender" on a challan); line paths stay as they are. */
export function fieldName(path: string, invoice: Pick<InvoiceOut, "document_kind">): string {
  const header = HEADER.find((field) => field.path === path);
  if (!header) return path.replaceAll("_", " ");
  return (invoice.document_kind === "delivery_challan" && CHALLAN_LABELS[path]) || header.label;
}

function IssuesPanel({ invoice, canEdit }: { invoice: InvoiceOut; canEdit: boolean }) {
  const resolve = useResolveIssue(invoice.id);
  const open = invoice.issues
    .filter((i) => !i.resolved)
    .sort((a, b) => SEVERITY[a.severity].rank - SEVERITY[b.severity].rank);
  const resolved = invoice.issues.length - open.length;

  return (
    <section className="surface p-6 sm:p-7" aria-labelledby="issues-title">
      <h2 id="issues-title" className="mb-5 flex items-baseline gap-3 text-xl font-semibold tracking-[-0.03em]">
        Checks{" "}
        <span className="font-mono text-xs font-normal tracking-normal text-muted-foreground">
          {open.length === 0 ? "all clear" : `${open.length} open`}
          {resolved > 0 && `, ${resolved} resolved`}
        </span>
      </h2>
      {open.length === 0 ? (
        <p className="flex items-center gap-2.5 rounded-2xl bg-success-soft px-4 py-3 text-sm text-success">
          <Check className="size-4 animate-pop" strokeWidth={2} aria-hidden /> Nothing needs attention.
        </p>
      ) : (
        <ul className="space-y-2">
          {open.map((issue) => {
            const { icon: Icon, tone, soft } = SEVERITY[issue.severity];
            return (
              <li key={issue.id} className={cn("flex items-start gap-3 rounded-2xl px-4 py-3.5", soft)}>
                <Icon className={cn("mt-0.5 size-4 shrink-0", tone)} strokeWidth={1.75} aria-hidden />
                <div className="min-w-0 flex-1 text-sm">
                  <p className={cn("font-medium", tone)}>
                    {issue.rule_code.replaceAll("_", " ").toLowerCase()}
                    {issue.field && (
                      <span className="font-normal"> · {fieldName(issue.field, invoice)}</span>
                    )}
                  </p>
                  <p className="text-foreground">{issue.message}</p>
                  {issue.expected !== null && (
                    <p className="text-muted-foreground">
                      Expected <span className="font-mono">{issue.expected}</span>, found{" "}
                      <span className="font-mono">{issue.actual ?? "nothing"}</span>
                    </p>
                  )}
                  {Array.isArray(issue.details.candidates) && (
                    <p className="text-muted-foreground">
                      Possible:{" "}
                      {(issue.details.candidates as string[])
                        .map((c) => (issue.rule_code === "AMBIGUOUS_DATE" ? formatDate(c) : c))
                        .join(" or ")}
                    </p>
                  )}
                  {typeof issue.details.invoice_id === "string" && (
                    <Link
                      href={`/invoices/${issue.details.invoice_id}`}
                      className="font-medium underline decoration-line-strong underline-offset-4 hover:decoration-foreground"
                    >
                      Open the other invoice
                    </Link>
                  )}
                </div>
                {canEdit && (
                  <Button
                    variant="outline"
                    size="xs"
                    className="shrink-0"
                    disabled={resolve.isPending}
                    onClick={() =>
                      resolve.mutate(
                        { issueId: issue.id },
                        { onError: (e) => toast.error(e instanceof ApiError ? e.message : "Failed") },
                      )
                    }
                  >
                    Resolve
                  </Button>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

function HistoryPanel({ invoiceId, myId }: { invoiceId: string; myId: string | undefined }) {
  const history = useCorrections(invoiceId);
  if (!history.data?.length) return null;
  return (
    <section className="surface p-6 sm:p-7">
      <h2 className="mb-5 flex items-center gap-2 text-xl font-semibold tracking-[-0.03em]">
        <History className="size-4 text-muted-foreground" strokeWidth={1.75} aria-hidden />
        History
      </h2>
      <ol className="space-y-4 text-sm">
        {[...history.data].reverse().map((c) => {
          const show = (val: unknown) =>
            val === null || val === undefined
              ? "empty"
              : c.field_path === "invoice_date"
                ? formatDate(String(val))
                : String(val);
          return (
            <li key={c.id} className="border-s-2 border-line-strong ps-4">
              <p>
                <span className="font-medium">{c.field_path}</span>:{" "}
                <span className="font-mono text-muted-foreground line-through">
                  {show(c.old_value)}
                </span>{" "}
                → <span className="font-mono">{show(c.new_value)}</span>
              </p>
              <p className="text-xs text-muted-foreground">
                {c.user_id === myId ? "You" : "A reviewer"} · {formatDateTime(c.created_at)} · v
                {c.invoice_version}
                {c.reason && ` · “${c.reason}”`}
              </p>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
