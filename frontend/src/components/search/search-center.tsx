"use client";

import { ArrowUpRight, Download } from "lucide-react";
import Link from "next/link";
import { useDeferredValue, useState, type ReactNode } from "react";
import { toast } from "sonner";

import { InvoiceStatusPill } from "@/components/review/invoice-review";
import { Button } from "@/components/ui/button";
import { Input, SearchInput } from "@/components/ui/field";
import { Segmented } from "@/components/ui/segmented";
import {
  ApiError,
  exportInvoicesCsv,
  type InvoiceFilters,
  type SearchHit,
  type SearchMode,
} from "@/lib/api";
import { formatDate, formatMoney, parseDateInput } from "@/lib/format";
import { useInvoices, useSearch } from "@/lib/queries";

const MODES: { value: SearchMode; label: string; hint: string }[] = [
  { value: "hybrid", label: "Best of both", hint: "Words and meaning, merged" },
  { value: "keyword", label: "Exact words", hint: 'Stems words; "quotes" for a phrase, -word to exclude' },
  { value: "semantic", label: "By meaning", hint: "Finds related wording: office paper → A4 Paper" },
];

export function SearchCenter() {
  const [tab, setTab] = useState<"text" | "fields">("text");
  return (
    <div className="space-y-8">
      <Segmented
        kind="tabs"
        label="What to search"
        options={[
          { value: "text", label: "Document text" },
          { value: "fields", label: "Invoice fields" },
        ]}
        value={tab}
        onChange={setTab}
      />
      {tab === "text" ? <TextSearch /> : <FieldSearch />}
    </div>
  );
}

// Generic invoice wording (not data): a quick way to see what each search mode finds.
const EXAMPLES = ["total due", "VAT", "bill to", "office furniture", "late payment fee"];

function TextSearch() {
  const [text, setText] = useState("");
  const [mode, setMode] = useState<SearchMode>("hybrid");
  const q = useDeferredValue(text.trim());
  const result = useSearch(q, mode);

  return (
    <div className="space-y-6">
      <SearchInput
        aria-label="Search the text of every document"
        autoFocus
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder="Search every page: a supplier, a product, a phrase…"
        className="h-16 rounded-3xl ps-12 text-lg sm:text-xl"
      />
      <div className="flex flex-wrap items-center gap-3">
        <Segmented
          kind="radio"
          size="sm"
          label="Search mode"
          options={MODES.map((m) => ({ value: m.value, label: m.label, title: m.hint }))}
          value={mode}
          onChange={setMode}
        />
        <span className="text-sm text-muted-foreground">
          {MODES.find((m) => m.value === mode)?.hint}
        </span>
      </div>

      {result.data && !result.data.semantic_available && mode !== "keyword" && (
        <p className="rounded-2xl bg-info-soft px-4 py-3 text-sm text-info">
          Search by meaning is not available on this server, so these are exact-word results.
        </p>
      )}
      {result.isError && (
        <p role="alert" className="rounded-3xl bg-danger-soft px-5 py-4 text-danger">
          {result.error instanceof ApiError ? result.error.message : "Search failed."}
        </p>
      )}
      {q.length < 2 && (
        <div className="surface space-y-5 p-7 sm:p-9">
          <p className="eyebrow">Start here</p>
          <p className="max-w-lg text-2xl font-semibold tracking-[-0.03em]">
            Type at least two characters, or try one of these.
          </p>
          <div className="flex flex-wrap gap-2">
            {EXAMPLES.map((example) => (
              <button
                key={example}
                type="button"
                data-press=""
                onClick={() => setText(example)}
                className="h-9 rounded-full border bg-background px-4 text-sm transition-colors hover:border-line-strong hover:bg-marker-soft"
              >
                {example}
              </button>
            ))}
          </div>
        </div>
      )}
      {q.length >= 2 && result.data?.hits.length === 0 && (
        <p className="surface px-7 py-10 text-muted-foreground">
          Nothing found for <span className="font-medium text-foreground">“{q}”</span>.
        </p>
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
      <Link href={href} className="card-hover group/cta surface block p-6">
        <div className="mb-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
          <span className="font-medium">{hit.original_filename}</span>
          <span className="font-mono text-xs text-muted-foreground">p. {hit.page_no}</span>
          <span className="eyebrow ms-auto">{hit.sources.join(" + ")}</span>
          <ArrowUpRight className="nudge size-4 text-muted-foreground" strokeWidth={1.75} aria-hidden />
        </div>
        <p className="leading-relaxed text-foreground/85">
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
      <mark key={start} className="rounded-[0.3rem] bg-marker px-0.5 font-medium text-marker-ink">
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
    const trimmed = value.trim();
    if (!trimmed) continue;
    if (key === "date_from" || key === "date_to") {
      const iso = parseDateInput(trimmed);
      if (iso) (query as Record<string, string>)[key] = iso;
    } else {
      (query as Record<string, string>)[key] = trimmed;
    }
  }
  const invoices = useInvoices(query);

  function field(key: keyof typeof form, label: string, kind: "text" | "date" = "text") {
    return (
      <label className="space-y-2 text-sm">
        <span className="block font-medium">{label}</span>
        <Input
          type="text"
          value={form[key]}
          placeholder={kind === "date" ? "DD-MM-YYYY" : undefined}
          inputMode={key.startsWith("amount") ? "decimal" : kind === "date" ? "numeric" : undefined}
          maxLength={key === "currency" ? 3 : kind === "date" ? 10 : undefined}
          onChange={(e) => setForm((f) => ({ ...f, [key]: e.target.value }))}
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
      <div className="surface grid gap-4 p-6 sm:grid-cols-2 sm:p-7 lg:grid-cols-4 xl:grid-cols-7">
        {field("supplier", "Supplier")}
        {field("number", "Invoice number")}
        {field("date_from", "From", "date")}
        {field("date_to", "To", "date")}
        {field("amount_min", "Total from")}
        {field("amount_max", "Total to")}
        {field("currency", "Currency")}
      </div>
      <div className="flex items-center gap-3">
        <span className="eyebrow">
          {invoices.data ? `${invoices.data.total} invoice${invoices.data.total === 1 ? "" : "s"}` : "…"}
        </span>
        <Button variant="outline" size="sm" className="ms-auto" onClick={() => void exportCsv()}>
          <Download strokeWidth={1.75} aria-hidden />
          Export CSV
        </Button>
      </div>
      {invoices.isError && (
        <p role="alert" className="rounded-3xl bg-danger-soft px-5 py-4 text-danger">
          {invoices.error instanceof ApiError ? invoices.error.message : "Search failed."}
        </p>
      )}
      <div className="surface relative overflow-x-auto">
        <table className="w-full min-w-[44rem] text-sm">
          <thead className="border-b text-left">
            <tr className="eyebrow">
              <th className="px-6 py-3.5 font-medium">Number</th>
              <th className="px-6 py-3.5 font-medium">Supplier</th>
              <th className="px-6 py-3.5 font-medium">Date</th>
              <th className="px-6 py-3.5 text-right font-medium">Total</th>
              <th className="px-6 py-3.5 font-medium">Status</th>
            </tr>
          </thead>
          <tbody>
            {invoices.data?.items.map((invoice) => (
              <tr key={invoice.id} className="border-b transition-colors last:border-0 hover:bg-surface-hover">
                <td className="px-6 py-4">
                  <Link
                    href={`/invoices/${invoice.id}`}
                    className="font-medium underline decoration-transparent underline-offset-4 transition-colors hover:decoration-line-strong"
                  >
                    {invoice.invoice_number ?? "No number"}
                  </Link>
                </td>
                <td className="px-6 py-4">{invoice.supplier_name ?? "—"}</td>
                <td className="px-6 py-4 whitespace-nowrap text-muted-foreground">{formatDate(invoice.invoice_date)}</td>
                <td className="px-6 py-4 text-right font-medium tabular-nums">
                  {formatMoney(invoice.total, invoice.currency)}
                </td>
                <td className="px-6 py-4">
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
