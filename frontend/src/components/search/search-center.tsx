"use client";

import { Download, Search } from "lucide-react";
import Link from "next/link";
import { useDeferredValue, useState, type ReactNode } from "react";
import { toast } from "sonner";

import { InvoiceStatusPill } from "@/components/review/invoice-review";
import { Button } from "@/components/ui/button";
import {
  ApiError,
  exportInvoicesCsv,
  type InvoiceFilters,
  type SearchHit,
  type SearchMode,
} from "@/lib/api";
import { formatDate, formatMoney } from "@/lib/format";
import { useInvoices, useSearch } from "@/lib/queries";
import { cn } from "@/lib/utils";

const MODES: { value: SearchMode; label: string; hint: string }[] = [
  { value: "hybrid", label: "Best of both", hint: "Words and meaning, merged" },
  { value: "keyword", label: "Exact words", hint: 'Stems words; "quotes" for a phrase, -word to exclude' },
  { value: "semantic", label: "By meaning", hint: "Finds related wording: office paper → A4 Paper" },
];

export function SearchCenter() {
  const [tab, setTab] = useState<"text" | "fields">("text");
  return (
    <div className="space-y-6">
      <div role="tablist" aria-label="What to search" className="flex gap-2">
        {(
          [
            ["text", "Document text"],
            ["fields", "Invoice fields"],
          ] as const
        ).map(([value, label]) => (
          <button
            key={value}
            role="tab"
            type="button"
            aria-selected={tab === value}
            onClick={() => setTab(value)}
            className={cn(
              "h-10 rounded-[10px] px-4 text-sm font-semibold",
              tab === value ? "bg-brand text-on-brand" : "border bg-card text-muted-foreground",
            )}
          >
            {label}
          </button>
        ))}
      </div>
      {tab === "text" ? <TextSearch /> : <FieldSearch />}
    </div>
  );
}

function TextSearch() {
  const [text, setText] = useState("");
  const [mode, setMode] = useState<SearchMode>("hybrid");
  const q = useDeferredValue(text.trim());
  const result = useSearch(q, mode);

  return (
    <div className="space-y-5">
      <label className="relative block">
        <span className="sr-only">Search the text of every document</span>
        <Search className="pointer-events-none absolute top-1/2 left-4 size-5 -translate-y-1/2 text-muted-foreground" strokeWidth={1.75} aria-hidden />
        <input
          type="search"
          autoFocus
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Search every page: a supplier, a product, a phrase…"
          className="h-12 w-full rounded-2xl border bg-card ps-12 pe-4 text-base shadow-xs outline-none focus-visible:border-brand focus-visible:ring-3 focus-visible:ring-brand/20"
        />
      </label>
      <div role="radiogroup" aria-label="Search mode" className="flex flex-wrap gap-2">
        {MODES.map((m) => (
          <button
            key={m.value}
            type="button"
            role="radio"
            aria-checked={mode === m.value}
            title={m.hint}
            onClick={() => setMode(m.value)}
            className={cn(
              "h-9 rounded-full border px-4 text-sm font-semibold",
              mode === m.value ? "border-brand bg-brand-soft text-brand-text" : "bg-card text-muted-foreground",
            )}
          >
            {m.label}
          </button>
        ))}
        <span className="self-center text-xs text-muted-foreground">
          {MODES.find((m) => m.value === mode)?.hint}
        </span>
      </div>

      {result.data && !result.data.semantic_available && mode !== "keyword" && (
        <p className="rounded-xl bg-info-soft px-4 py-2 text-sm text-info">
          Search by meaning is not available on this server, so these are exact-word results.
        </p>
      )}
      {result.isError && (
        <p role="alert" className="rounded-xl bg-danger-soft px-4 py-3 text-danger">
          {result.error instanceof ApiError ? result.error.message : "Search failed."}
        </p>
      )}
      {q.length >= 2 && result.data?.hits.length === 0 && (
        <p className="text-muted-foreground">Nothing found for “{q}”.</p>
      )}
      <ul className="space-y-3">
        {result.data?.hits.map((hit) => (
          <HitCard key={`${hit.document_id}-${hit.page_no}`} hit={hit} />
        ))}
      </ul>
    </div>
  );
}

function HitCard({ hit }: { hit: SearchHit }) {
  const href = hit.invoice_id ? `/invoices/${hit.invoice_id}` : `/documents/${hit.document_id}`;
  return (
    <li>
      <Link href={href} className="card-lift block rounded-2xl border bg-card p-4 shadow-xs">
        <div className="mb-1 flex flex-wrap items-center gap-2 text-sm">
          <span className="font-semibold text-heading">{hit.original_filename}</span>
          <span className="text-muted-foreground">page {hit.page_no}</span>
          <span className="ms-auto text-xs text-muted-foreground">
            {hit.sources.join(" + ")}
          </span>
        </div>
        <p className="text-sm text-foreground">
          <Highlighted text={hit.snippet} spans={hit.highlights} />
        </p>
      </Link>
    </li>
  );
}

/** The snippet with matched words marked. Offsets, not HTML: document text is never
 *  rendered as markup. */
function Highlighted({ text, spans }: { text: string; spans: number[][] }) {
  const parts: ReactNode[] = [];
  let at = 0;
  for (const [start, end] of spans) {
    if (start < at || end > text.length) continue;
    parts.push(text.slice(at, start));
    parts.push(
      <mark key={start} className="rounded bg-gold-soft px-0.5 font-semibold text-foreground">
        {text.slice(start, end)}
      </mark>,
    );
    at = end;
  }
  parts.push(text.slice(at));
  return <>{parts}</>;
}

function FieldSearch() {
  const [form, setForm] = useState({
    supplier: "",
    number: "",
    date_from: "",
    date_to: "",
    amount_min: "",
    amount_max: "",
    currency: "",
  });
  const filters = useDeferredValue(form);
  const query: InvoiceFilters = { sort: "-invoice_date", limit: 50 };
  for (const [key, value] of Object.entries(filters)) {
    if (value.trim()) (query as Record<string, string>)[key] = value.trim();
  }
  const invoices = useInvoices(query);

  function field(key: keyof typeof form, label: string, type = "text") {
    return (
      <label className="space-y-1 text-sm">
        <span className="font-semibold">{label}</span>
        <input
          type={type}
          value={form[key]}
          inputMode={key.startsWith("amount") ? "decimal" : undefined}
          maxLength={key === "currency" ? 3 : undefined}
          onChange={(e) => setForm((f) => ({ ...f, [key]: e.target.value }))}
          className="h-9 w-full rounded-[10px] border bg-card px-3"
        />
      </label>
    );
  }

  async function exportCsv() {
    try {
      const url = URL.createObjectURL(await exportInvoicesCsv(query));
      const link = document.createElement("a");
      link.href = url;
      link.download = "invoices.csv";
      link.click();
      URL.revokeObjectURL(url);
    } catch (error) {
      toast.error(error instanceof ApiError ? error.message : "Export failed");
    }
  }

  return (
    <div className="space-y-5">
      <div className="grid gap-3 rounded-2xl border bg-card p-4 sm:grid-cols-3 lg:grid-cols-7">
        {field("supplier", "Supplier")}
        {field("number", "Invoice number")}
        {field("date_from", "From", "date")}
        {field("date_to", "To", "date")}
        {field("amount_min", "Total from")}
        {field("amount_max", "Total to")}
        {field("currency", "Currency")}
      </div>
      <div className="flex items-center gap-3">
        <span className="text-sm text-muted-foreground">
          {invoices.data ? `${invoices.data.total} invoice${invoices.data.total === 1 ? "" : "s"}` : "…"}
        </span>
        <Button variant="outline" className="ms-auto h-9 rounded-[10px]" onClick={() => void exportCsv()}>
          <Download strokeWidth={1.75} aria-hidden />
          Export CSV
        </Button>
      </div>
      {invoices.isError && (
        <p role="alert" className="rounded-xl bg-danger-soft px-4 py-3 text-danger">
          {invoices.error instanceof ApiError ? invoices.error.message : "Search failed."}
        </p>
      )}
      <div className="overflow-x-auto rounded-2xl border bg-card shadow-xs">
        <table className="w-full min-w-[44rem] text-sm">
          <thead className="border-b bg-surface-soft text-left text-xs text-muted-foreground uppercase">
            <tr>
              <th className="px-4 py-3 font-semibold">Number</th>
              <th className="px-4 py-3 font-semibold">Supplier</th>
              <th className="px-4 py-3 font-semibold">Date</th>
              <th className="px-4 py-3 text-right font-semibold">Total</th>
              <th className="px-4 py-3 font-semibold">Status</th>
            </tr>
          </thead>
          <tbody>
            {invoices.data?.items.map((invoice) => (
              <tr key={invoice.id} className="border-b last:border-0 hover:bg-surface-hover">
                <td className="px-4 py-3">
                  <Link href={`/invoices/${invoice.id}`} className="font-semibold text-heading hover:underline">
                    {invoice.invoice_number ?? "No number"}
                  </Link>
                </td>
                <td className="px-4 py-3">{invoice.supplier_name ?? "—"}</td>
                <td className="px-4 py-3 whitespace-nowrap">{formatDate(invoice.invoice_date)}</td>
                <td className="px-4 py-3 text-right tabular-nums">
                  {formatMoney(invoice.total, invoice.currency)}
                </td>
                <td className="px-4 py-3">
                  <InvoiceStatusPill status={invoice.status} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
