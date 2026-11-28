"use client";

import { ChevronLeft, ChevronRight, ClipboardCheck } from "lucide-react";
import Link from "next/link";
import { useDeferredValue, useState } from "react";

import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api";
import { formatDate, formatMoney } from "@/lib/format";
import { useInvoices, useStats } from "@/lib/queries";

const PAGE_SIZE = 25;
const SORTS = [
  { value: "created_at", label: "Oldest first" },
  { value: "-created_at", label: "Newest first" },
  { value: "-total", label: "Largest total" },
  { value: "invoice_date", label: "Invoice date" },
];

/** Invoices waiting for a person, oldest first (first in, first checked). */
export function ReviewQueue() {
  const [rule, setRule] = useState("");
  const [supplierText, setSupplierText] = useState("");
  const [sort, setSort] = useState("created_at");
  const [page, setPage] = useState(0);
  const supplier = useDeferredValue(supplierText.trim());
  const stats = useStats();
  const query = useInvoices({
    status: ["needs_review"],
    rule_code: rule || undefined,
    supplier: supplier.length >= 2 ? supplier : undefined,
    sort,
    limit: PAGE_SIZE,
    offset: page * PAGE_SIZE,
  });
  const data = query.data;
  const rules = Object.entries(stats.data?.open_issues_by_rule ?? {});

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-3">
        <select
          aria-label="Problem"
          value={rule}
          onChange={(e) => {
            setRule(e.target.value);
            setPage(0);
          }}
          className="h-9 rounded-[10px] border bg-card px-3 text-sm"
        >
          <option value="">Every problem</option>
          {rules.map(([code, count]) => (
            <option key={code} value={code}>
              {code.replaceAll("_", " ").toLowerCase()} ({count})
            </option>
          ))}
        </select>
        <input
          type="search"
          aria-label="Supplier"
          placeholder="Supplier"
          value={supplierText}
          onChange={(e) => {
            setSupplierText(e.target.value);
            setPage(0);
          }}
          className="h-9 w-52 rounded-[10px] border bg-card px-3 text-sm"
        />
        <select
          aria-label="Order"
          value={sort}
          onChange={(e) => setSort(e.target.value)}
          className="h-9 rounded-[10px] border bg-card px-3 text-sm"
        >
          {SORTS.map((s) => (
            <option key={s.value} value={s.value}>
              {s.label}
            </option>
          ))}
        </select>
        {data && (
          <span className="ms-auto text-sm text-muted-foreground">
            {data.total} waiting{rule || supplier ? " (filtered)" : ""}
          </span>
        )}
      </div>

      {query.isError ? (
        <p role="alert" className="rounded-xl bg-danger-soft px-4 py-3 text-danger">
          {query.error instanceof ApiError ? query.error.message : "The queue could not be loaded."}
        </p>
      ) : data && data.items.length === 0 ? (
        <div className="flex flex-col items-center gap-3 rounded-2xl border bg-card px-6 py-16 text-center">
          <span className="icon-chip">
            <ClipboardCheck className="size-5" strokeWidth={1.75} aria-hidden />
          </span>
          <p className="font-semibold text-heading">
            {rule || supplier ? "Nothing matches these filters" : "Nothing to review"}
          </p>
          <p className="text-sm text-muted-foreground">
            Invoices land here when a check fails or a value couldn&apos;t be proven.
          </p>
        </div>
      ) : (
        <ul className="space-y-2">
          {data?.items.map((invoice) => (
            <li key={invoice.id}>
              <Link
                href={`/invoices/${invoice.id}`}
                className="card-lift flex flex-wrap items-center gap-x-6 gap-y-1 rounded-2xl border bg-card px-5 py-4 shadow-xs"
              >
                <span className="min-w-40 font-semibold text-heading">
                  {invoice.invoice_number ?? "No number"}
                </span>
                <span className="min-w-48 flex-1 truncate text-muted-foreground">
                  {invoice.supplier_name ?? "Unknown supplier"}
                </span>
                <span className="text-sm text-muted-foreground">{formatDate(invoice.invoice_date)}</span>
                <span className="min-w-32 text-right font-semibold tabular-nums">
                  {formatMoney(invoice.total, invoice.currency)}
                </span>
                <span className="text-sm font-semibold text-brand-text">Review →</span>
              </Link>
            </li>
          ))}
          {!data &&
            Array.from({ length: 4 }, (_, i) => (
              <li key={i} className="h-16 animate-pulse rounded-2xl bg-muted" />
            ))}
        </ul>
      )}

      {data && data.total > PAGE_SIZE && (
        <nav aria-label="Pages" className="flex items-center justify-end gap-3 text-sm">
          <Button variant="outline" size="icon" aria-label="Previous page" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>
            <ChevronLeft strokeWidth={1.75} aria-hidden />
          </Button>
          <Button
            variant="outline"
            size="icon"
            aria-label="Next page"
            disabled={(page + 1) * PAGE_SIZE >= data.total}
            onClick={() => setPage((p) => p + 1)}
          >
            <ChevronRight strokeWidth={1.75} aria-hidden />
          </Button>
        </nav>
      )}
    </div>
  );
}
