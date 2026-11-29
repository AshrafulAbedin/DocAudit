import {
  ArrowUpRight,
  FileStack,
  GitCompareArrows,
  ScanText,
  ShieldCheck,
} from "lucide-react";
import Link from "next/link";
import type { CSSProperties } from "react";
import { Suspense } from "react";

import { WorkspacePanel } from "@/components/site/workspace-panel";
import { Skeleton } from "@/components/ui/skeleton";
import { OverviewUpload } from "@/components/upload/overview-upload";

const stagger = (i: number) => ({ "--i": i }) as CSSProperties;

const STAGES = [
  {
    step: "01",
    title: "Ingest anything",
    icon: FileStack,
    body: "Multi-page PDFs (up to 1,000 pages), phone photos, scans, multi-frame TIFFs, and Excel or CSV ledgers—validated by content, not filename.",
  },
  {
    step: "02",
    title: "Read with evidence",
    icon: ScanText,
    body: "Extracts text layers or runs English & Bangla OCR, then pulls invoice and challan fields with exact source quotes. Unreadable values stay empty—never invented.",
  },
  {
    step: "03",
    title: "Check every number",
    icon: ShieldCheck,
    body: "Deterministic Decimal math verifies line items, subtotals, taxes, and totals, flags duplicates across uploads, and catches ambiguous dates or currencies.",
  },
  {
    step: "04",
    title: "Cross-verify & review",
    icon: GitCompareArrows,
    body: "Compare PDFs against Excel registers or other PDFs, inspect highlighted evidence beside the page image, record audited corrections, and export clean CSVs.",
  },
] as const;

const WORKSPACE_LINKS = [
  { href: "/documents", label: "Documents", hint: "Track uploads, OCR progress & retry" },
  { href: "/review", label: "Review queue", hint: "Inspect flagged invoices with evidence" },
  { href: "/compare", label: "Cross-verify", hint: "Match PDFs against Excel ledgers" },
  { href: "/search", label: "Search & export", hint: "Keyword, semantic & field filters" },
] as const;

/** Home: hero + drop zone first, followed by a clear overview of the pipeline and workspace. */
export default function OverviewPage() {
  return (
    <div className="flex flex-1 flex-col">
      <section className="shell stagger grid items-start gap-10 py-12 sm:py-16 lg:grid-cols-[minmax(0,1fr)_22rem] lg:gap-12">
        <div className="min-w-0 space-y-8">
          <div className="animate-rise space-y-5" style={stagger(0)}>
            <h1 className="display text-[2.75rem] sm:text-6xl lg:text-[4.5rem]">
              Audit invoices <span className="marker">with evidence</span>.
            </h1>
            <p className="max-w-xl text-lg leading-relaxed text-muted-foreground">
              Drop PDFs, scans or spreadsheets. Every field is read with the exact text it came
              from, every total is checked, and what can&apos;t be proven waits for you.
            </p>
          </div>
          <div className="animate-rise" style={stagger(1)}>
            <Suspense fallback={<Skeleton className="h-60 rounded-3xl" />}>
              <OverviewUpload />
            </Suspense>
          </div>
        </div>

        <div className="animate-rise lg:sticky lg:top-24" style={stagger(2)}>
          <WorkspacePanel />
        </div>
      </section>

      <section
        aria-labelledby="how-it-works"
        className="shell stagger space-y-8 border-t border-border/70 py-14 sm:py-20"
      >
        <div className="animate-rise max-w-2xl space-y-3" style={stagger(0)}>
          <p className="eyebrow">What DocAudit does</p>
          <h2 id="how-it-works" className="display text-3xl sm:text-4xl">
            From raw bills to <span className="marker">verified ledgers</span>.
          </h2>
          <p className="text-base leading-relaxed text-muted-foreground">
            Built for real-world invoices, payment vouchers, delivery challans, and accounting
            spreadsheets—keeping every extracted figure tied directly to the page it came from.
          </p>
        </div>

        <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
          {STAGES.map((stage, index) => {
            const Icon = stage.icon;
            return (
              <article
                key={stage.step}
                style={stagger(index + 1)}
                className="animate-rise surface flex flex-col gap-4 p-6"
              >
                <div className="flex items-center justify-between">
                  <span className="eyebrow">{stage.step}</span>
                  <span className="inline-flex size-10 items-center justify-center rounded-2xl bg-marker-soft text-foreground">
                    <Icon className="size-5" strokeWidth={1.75} aria-hidden />
                  </span>
                </div>
                <div className="space-y-2">
                  <h3 className="text-lg font-semibold tracking-[-0.02em]">{stage.title}</h3>
                  <p className="text-sm leading-relaxed text-muted-foreground">{stage.body}</p>
                </div>
              </article>
            );
          })}
        </div>

        <div
          style={stagger(5)}
          className="animate-rise surface grid gap-6 p-6 sm:p-8 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)] lg:items-center"
        >
          <div className="space-y-2">
            <p className="eyebrow">Built for audit trails</p>
            <h3 className="text-2xl font-semibold tracking-[-0.03em]">
              Zero invented numbers. Full review history.
            </h3>
            <p className="text-sm leading-relaxed text-muted-foreground">
              Money is stored with exact Decimal precision, dates follow{" "}
              <span className="font-mono text-foreground">DD-MM-YYYY</span>, and every manual
              correction is versioned with who changed it and why.
            </p>
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            {WORKSPACE_LINKS.map((item) => (
              <Link
                key={item.href}
                href={item.href}
                className="card-hover group/cta flex items-start justify-between gap-3 rounded-2xl border bg-background/70 px-4 py-3.5"
              >
                <span className="min-w-0">
                  <span className="block text-sm font-semibold">{item.label}</span>
                  <span className="block text-xs text-muted-foreground">{item.hint}</span>
                </span>
                <ArrowUpRight
                  className="nudge mt-0.5 size-4 shrink-0 text-muted-foreground"
                  strokeWidth={1.75}
                  aria-hidden
                />
              </Link>
            ))}
          </div>
        </div>
      </section>
    </div>
  );
}
