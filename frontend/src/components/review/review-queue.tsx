"use client";

import { ArrowRight, ChevronLeft, ChevronRight } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useDeferredValue, useState } from "react";

import { Button } from "@/components/ui/button";
import { NativeSelect, SearchInput } from "@/components/ui/field";
import { Skeleton } from "@/components/ui/skeleton";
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
  // ?rule=CODE: opened from a dashboard row, already filtered to that check.
  const params = useSearchParams();
  const [rule, setRule] = useState(params.get("rule") ?? "");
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
      <div className="flex flex-wrap items-center gap-2.5">
        <NativeSelect
          aria-label="Problem"
          value={rule}
          onChange={(e) => {
            setRule(e.target.value);
            setPage(0);
          }}
          className="rounded-full"
        >
          <option value="">Every problem</option>
          {rules.map(([code, count]) => (
            <option key={code} value={code}>
              {code.replaceAll("_", " ").toLowerCase()} ({count})
            </option>
          ))}
        </NativeSelect>
        <SearchInput
          aria-label="Supplier"
          placeholder="Supplier"
          value={supplierText}
          onChange={(e) => {
            setSupplierText(e.target.value);
            setPage(0);
          }}
          wrapperClassName="w-full sm:w-56"
          className="rounded-full"
        />
        <NativeSelect
          aria-label="Order"
          value={sort}
          onChange={(e) => setSort(e.target.value)}
          className="rounded-full"
        >
          {SORTS.map((s) => (
            <option key={s.value} value={s.value}>
              {s.label}
            </option>
          ))}
        </NativeSelect>
        {data && (
          <span className="eyebrow ms-auto">
            {data.total} waiting{rule || supplier ? " · filtered" : ""}
          </span>
        )}
      </div>

      {query.isError ? (
        <p role="alert" className="rounded-3xl bg-danger-soft px-5 py-4 text-danger">
          {query.error instanceof ApiError ? query.error.message : "The queue could not be loaded."}
        </p>
      ) : data && data.items.length === 0 ? (
        <div className="surface flex flex-col items-start gap-5 px-7 py-14 sm:px-10 sm:py-16">
          <p className="eyebrow">{rule || supplier ? "No matches" : "Queue empty"}</p>
          <p className="display max-w-lg text-3xl sm:text-4xl">
            {rule || supplier ? (
              "Nothing matches these filters."
            ) : (
              <>
                Nothing to review. <span className="marker">All clear.</span>
              </>
            )}
          </p>
          <p className="max-w-md leading-relaxed text-muted-foreground">
            Invoices land here when a check fails or a value couldn&apos;t be proven.
          </p>
        </div>
      ) : (
        <ul className="surface divide-y overflow-hidden">
          {data?.items.map((invoice) => (
            <li key={invoice.id}>
              <Link
                href={`/invoices/${invoice.id}`}
                className="group/cta grid gap-x-6 gap-y-1 px-5 py-5 transition-colors hover:bg-surface-hover sm:grid-cols-[minmax(0,12rem)_minmax(0,1fr)_auto_auto] sm:items-center sm:px-7"
              >
                <span className="flex items-center gap-2 font-medium">
                  <span className="truncate">{invoice.invoice_number ?? "No number"}</span>
                  {invoice.document_kind === "delivery_challan" && (
                    <span className="rounded-full bg-marker-soft px-2 py-0.5 font-mono text-[0.625rem] tracking-wide text-foreground uppercase">
                      challan
                    </span>
                  )}
                </span>
                <span className="truncate text-muted-foreground">
                  {invoice.supplier_name ?? "Unknown supplier"}
                  <span className="text-ink-faint"> · {formatDate(invoice.invoice_date)}</span>
                </span>
                <span className="text-lg font-semibold tracking-[-0.02em] tabular-nums sm:text-right">
                  {formatMoney(invoice.total, invoice.currency)}
                </span>
                <span className="hidden items-center gap-1.5 text-sm text-muted-foreground transition-colors group-hover/cta:text-foreground sm:inline-flex">
                  Review
                  <ArrowRight className="nudge size-4" strokeWidth={1.75} aria-hidden />
                </span>
              </Link>
            </li>
          ))}
          {!data &&
            Array.from({ length: 4 }, (_, i) => (
              <li key={i} className="px-7 py-5">
                <Skeleton className="h-8 rounded-xl" />
              </li>
            ))}
        </ul>
      )}

      {data && data.total > PAGE_SIZE && (
        <nav aria-label="Pages" className="flex items-center justify-end gap-2 text-sm">
          <Button variant="outline" size="icon-sm" aria-label="Previous page" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>
            <ChevronLeft strokeWidth={1.75} aria-hidden />
          </Button>
          <Button
            variant="outline"
            size="icon-sm"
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
