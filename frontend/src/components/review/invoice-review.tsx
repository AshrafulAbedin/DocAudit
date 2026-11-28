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
import { ApiError, type InvoiceChanges, type InvoiceOut, type IssueOut } from "@/lib/api";
import { hasRole } from "@/lib/auth";
import { formatDateTime } from "@/lib/format";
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
const LINE_COLUMNS = [
  { key: "description", label: "Description", kind: "text" },
  { key: "quantity", label: "Qty", kind: "money" },
  { key: "unit_price", label: "Unit price", kind: "money" },
  { key: "amount", label: "Amount", kind: "money" },
] as const;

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
      <p role="alert" className="rounded-xl bg-danger-soft px-4 py-3 text-danger">
        {notFound ? "This invoice does not exist." : "The invoice could not be loaded."}
      </p>
    );
  }
  if (!query.data) return <div className="h-96 animate-pulse rounded-2xl bg-muted" />;
  // A new version (saved by anyone) starts a fresh form from the saved values.
  return <Workspace key={query.data.version} invoice={query.data} refetch={() => void query.refetch()} />;
}

function Workspace({ invoice, refetch }: { invoice: InvoiceOut; refetch: () => void }) {
  const session = useSession();
  const canEdit = hasRole(session, "reviewer");
  const pages = useMemo(() => {
    const start = invoice.page_start ?? 1;
    const end = invoice.page_end ?? start;
    return Array.from({ length: end - start + 1 }, (_, i) => start + i);
  }, [invoice.page_start, invoice.page_end]);
  const [page, setPage] = useState(pages[0]);
  const [highlight, setHighlight] = useState<Highlight | null>(null);

  const initial = useMemo(() => {
    const values: Record<string, string> = {};
    for (const field of HEADER) values[field.path] = (invoice[field.path] as string | null) ?? "";
    for (const line of invoice.line_items) {
      for (const column of LINE_COLUMNS) {
        values[lineKey(line.line_no, column.key)] = (line[column.key] as string | null) ?? "";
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
    if (value !== initial[path]) changes[path] = value.trim() === "" ? null : value.trim();
  }
  const changed = Object.keys(changes).length;

  function showEvidence(evidence: unknown) {
    const e = evidence as { page?: number; start?: number; end?: number; quote?: string } | null;
    if (!e?.page) return;
    setPage(e.page);
    setHighlight({ page: e.page, start: e.start ?? null, end: e.end ?? null, quote: e.quote ?? "" });
  }

  function save(status?: "reviewed" | "rejected") {
    setErrors({});
    correct.mutate(
      { id: invoice.id, version: invoice.version, changes, reason: reason || null, status },
      {
        onSuccess: (saved) =>
          toast.success(
            status === "rejected"
              ? "Invoice rejected"
              : saved.status === "reviewed"
                ? "Saved: nothing left to review"
                : "Saved; some checks still need a look",
          ),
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
    <div className="space-y-6">
      <div className="flex flex-wrap items-center gap-3">
        <Link
          href={`/documents/${invoice.document_id}`}
          className="inline-flex items-center gap-1 text-sm font-semibold text-brand-text hover:underline"
        >
          <ArrowLeft className="size-4" strokeWidth={1.75} aria-hidden />
          Document
        </Link>
        <InvoiceStatusPill status={invoice.status} />
        <span className="text-xs text-muted-foreground">
          version {invoice.version} · {invoice.extraction_method}
          {invoice.prompt_version && ` · ${invoice.prompt_version}`}
        </span>
      </div>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.05fr)]">
        <div className="lg:sticky lg:top-28 lg:h-[calc(100vh-8.5rem)]">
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
            <p className="mt-2 text-xs text-muted-foreground">
              Evidence: <q className="font-medium text-foreground">{highlight.quote}</q>
            </p>
          )}
        </div>

        <div className="space-y-6">
          <IssuesPanel invoice={invoice} canEdit={canEdit} />

          <section className="rounded-2xl border bg-card p-5 shadow-xs">
            <h2 className="mb-4 font-bold text-heading">Fields</h2>
            <div className="grid gap-4 sm:grid-cols-2">
              {HEADER.map((field) => {
                const fieldIssues = issuesByField.get(field.path) ?? [];
                const worst = fieldIssues.sort(
                  (a, b) => SEVERITY[a.severity].rank - SEVERITY[b.severity].rank,
                )[0];
                const raw = invoice.raw_values[field.path] as string | undefined;
                const confidence = invoice.field_confidence[field.path] as number | undefined;
                const evidence = invoice.evidence[field.path];
                return (
                  <div key={field.path} className="space-y-1">
                    <div className="flex items-center gap-2">
                      <label htmlFor={`f-${field.path}`} className="text-sm font-semibold">
                        {field.label}
                      </label>
                      {confidence !== undefined && (
                        <span
                          className={cn(
                            "rounded-full px-1.5 text-[11px] font-semibold tabular-nums",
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
                        className="ms-auto inline-flex items-center gap-1 text-xs font-semibold text-brand-text disabled:text-muted-foreground disabled:opacity-60"
                        aria-label={`Show where ${field.label.toLowerCase()} was found`}
                      >
                        <Quote className="size-3.5" strokeWidth={1.75} aria-hidden />
                        {evidence ? "Evidence" : "No evidence"}
                      </button>
                    </div>
                    <input
                      id={`f-${field.path}`}
                      type={field.kind === "date" ? "date" : "text"}
                      inputMode={field.kind === "money" ? "decimal" : undefined}
                      readOnly={!canEdit}
                      value={drafts[field.path]}
                      placeholder="not found"
                      aria-invalid={errors[field.path] ? true : undefined}
                      aria-describedby={errors[field.path] ? `e-${field.path}` : undefined}
                      onChange={(e) => setDrafts((d) => ({ ...d, [field.path]: e.target.value }))}
                      className={cn(
                        "h-10 w-full rounded-[10px] border bg-background px-3 text-sm outline-none focus-visible:border-brand focus-visible:ring-3 focus-visible:ring-brand/20",
                        drafts[field.path] !== initial[field.path] && "border-gold ring-1 ring-gold",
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
                        Printed: <span className="font-mono">{raw}</span>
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
            <section className="rounded-2xl border bg-card p-5 shadow-xs">
              <h2 className="mb-4 font-bold text-heading">Line items</h2>
              <div className="overflow-x-auto">
                <table className="w-full min-w-[34rem] text-sm">
                  <thead className="text-left text-xs text-muted-foreground uppercase">
                    <tr>
                      {LINE_COLUMNS.map((c) => (
                        <th key={c.key} className="pb-2 font-semibold">
                          {c.label}
                        </th>
                      ))}
                      <th className="pb-2">
                        <span className="sr-only">Evidence</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {invoice.line_items.map((line) => (
                      <tr key={line.line_no} className="border-t">
                        {LINE_COLUMNS.map((column) => {
                          const path = lineKey(line.line_no, column.key);
                          const problem = issuesByField.get(path)?.[0];
                          return (
                            <td key={column.key} className="py-1.5 pe-2 align-top">
                              <input
                                aria-label={`Line ${line.line_no} ${column.label}`}
                                readOnly={!canEdit}
                                inputMode={column.kind === "money" ? "decimal" : undefined}
                                value={drafts[path]}
                                title={problem?.message}
                                onChange={(e) => setDrafts((d) => ({ ...d, [path]: e.target.value }))}
                                className={cn(
                                  "h-9 w-full rounded-lg border bg-background px-2 outline-none focus-visible:border-brand",
                                  column.kind === "money" && "text-right tabular-nums",
                                  drafts[path] !== initial[path] && "border-gold ring-1 ring-gold",
                                  problem && (problem.severity === "error" ? "border-danger" : "border-warning"),
                                  errors[path] && "border-danger",
                                )}
                              />
                            </td>
                          );
                        })}
                        <td className="py-1.5 align-top">
                          <Button
                            variant="ghost"
                            size="icon"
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
            <section className="rounded-2xl border bg-info-soft p-4 text-sm text-info">
              <h2 className="mb-1 font-semibold">Notes from extraction</h2>
              <ul className="list-disc space-y-0.5 ps-5">
                {invoice.warnings.map((w) => (
                  <li key={w}>{w}</li>
                ))}
              </ul>
            </section>
          )}

          {canEdit && (
            <section className="sticky bottom-3 z-10 space-y-3 rounded-2xl border bg-card/95 p-4 shadow-md backdrop-blur">
              <label htmlFor="reason" className="sr-only">
                Reason for the change
              </label>
              <input
                id="reason"
                placeholder="Reason (optional, kept in the history)"
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                maxLength={2000}
                className="h-9 w-full rounded-[10px] border bg-background px-3 text-sm"
              />
              <div className="flex flex-wrap gap-2">
                <Button
                  onClick={() => save()}
                  disabled={correct.isPending || changed === 0}
                  className="h-10 rounded-[10px] font-semibold"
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
                  onClick={() => save("reviewed")}
                  disabled={correct.isPending || invoice.status === "reviewed"}
                  className="h-10 rounded-[10px]"
                >
                  <Check strokeWidth={1.75} aria-hidden />
                  {changed > 0 ? "Save & mark reviewed" : "Mark reviewed"}
                </Button>
                <Button
                  variant="ghost"
                  onClick={() => save("rejected")}
                  disabled={correct.isPending || invoice.status === "rejected"}
                  className="ms-auto h-10 rounded-[10px] text-danger hover:bg-danger-soft hover:text-danger"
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
    <span className={cn("rounded-full px-2.5 py-0.5 text-xs font-semibold capitalize", style)}>
      {status.replace("_", " ")}
    </span>
  );
}

function IssuesPanel({ invoice, canEdit }: { invoice: InvoiceOut; canEdit: boolean }) {
  const resolve = useResolveIssue(invoice.id);
  const open = invoice.issues
    .filter((i) => !i.resolved)
    .sort((a, b) => SEVERITY[a.severity].rank - SEVERITY[b.severity].rank);
  const resolved = invoice.issues.length - open.length;

  return (
    <section className="rounded-2xl border bg-card p-5 shadow-xs" aria-labelledby="issues-title">
      <h2 id="issues-title" className="mb-3 font-bold text-heading">
        Checks{" "}
        <span className="text-sm font-normal text-muted-foreground">
          {open.length === 0 ? "all clear" : `${open.length} open`}
          {resolved > 0 && `, ${resolved} resolved`}
        </span>
      </h2>
      {open.length === 0 ? (
        <p className="flex items-center gap-2 text-sm text-success">
          <Check className="size-4" strokeWidth={1.75} aria-hidden /> Nothing needs attention.
        </p>
      ) : (
        <ul className="space-y-2">
          {open.map((issue) => {
            const { icon: Icon, tone, soft } = SEVERITY[issue.severity];
            return (
              <li key={issue.id} className={cn("flex items-start gap-3 rounded-xl px-3 py-2.5", soft)}>
                <Icon className={cn("mt-0.5 size-4 shrink-0", tone)} strokeWidth={1.75} aria-hidden />
                <div className="min-w-0 flex-1 text-sm">
                  <p className={cn("font-semibold", tone)}>
                    {issue.rule_code.replaceAll("_", " ").toLowerCase()}
                    {issue.field && <span className="font-normal"> · {issue.field}</span>}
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
                      Possible: {(issue.details.candidates as string[]).join(" or ")}
                    </p>
                  )}
                  {typeof issue.details.invoice_id === "string" && (
                    <Link
                      href={`/invoices/${issue.details.invoice_id}`}
                      className="font-semibold text-brand-text hover:underline"
                    >
                      Open the other invoice
                    </Link>
                  )}
                </div>
                {canEdit && (
                  <Button
                    variant="outline"
                    className="h-8 shrink-0 rounded-lg bg-card"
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
    <section className="rounded-2xl border bg-card p-5 shadow-xs">
      <h2 className="mb-3 flex items-center gap-2 font-bold text-heading">
        <History className="size-4" strokeWidth={1.75} aria-hidden />
        History
      </h2>
      <ol className="space-y-2 text-sm">
        {[...history.data].reverse().map((c) => (
          <li key={c.id} className="border-s-2 ps-3">
            <p>
              <span className="font-semibold">{c.field_path}</span>:{" "}
              <span className="font-mono text-muted-foreground line-through">{String(c.old_value ?? "empty")}</span>{" "}
              → <span className="font-mono">{String(c.new_value ?? "empty")}</span>
            </p>
            <p className="text-xs text-muted-foreground">
              {c.user_id === myId ? "You" : "A reviewer"} · {formatDateTime(c.created_at)} · v
              {c.invoice_version}
              {c.reason && ` · “${c.reason}”`}
            </p>
          </li>
        ))}
      </ol>
    </section>
  );
}
