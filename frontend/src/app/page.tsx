import {
  ArrowRight,
  BadgeCheck,
  ClipboardCheck,
  CloudUpload,
  FileStack,
  Quote,
  ScanText,
  ShieldCheck,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import type { CSSProperties } from "react";

import { StatusBadge } from "@/components/documents/status-badge";
import { Button } from "@/components/ui/button";

const stagger = (i: number) => ({ "--i": i }) as CSSProperties;

export default function OverviewPage() {
  return (
    <>
      <Hero />
      <Capabilities />
      <Pipeline />
    </>
  );
}

function Hero() {
  return (
    <section className="hero-backdrop">
      <div className="stagger mx-auto grid max-w-[82rem] items-center gap-12 px-4 pt-16 pb-24 sm:px-6 lg:grid-cols-[1.15fr_0.85fr] lg:pt-20">
        <div className="space-y-6">
          <p
            className="animate-rise inline-flex items-center gap-2 rounded-full border bg-card/70 px-3 py-1 text-sm font-medium text-muted-foreground shadow-xs backdrop-blur"
            style={stagger(0)}
          >
            <span aria-hidden className="size-1.5 rounded-full bg-gold" />
            Invoice document intelligence
          </p>
          <h1
            className="animate-rise text-4xl leading-[1.1] font-extrabold text-heading sm:text-5xl lg:text-[3.4rem]"
            style={stagger(1)}
          >
            Audit invoices <span className="text-gold-accent">with evidence</span>,
            not guesswork
          </h1>
          <p className="animate-rise max-w-xl text-lg text-muted-foreground" style={stagger(2)}>
            Upload PDFs, scans and spreadsheets. DocAudit reads every page, extracts the fields
            with the exact text they came from, and checks that the numbers add up.
          </p>

          <div className="grid gap-4 pt-2 sm:grid-cols-2">
            <ActionCard
              index={3}
              icon={CloudUpload}
              title="Upload documents"
              text="Drop a batch: PDFs up to ~1000 pages, JPG/PNG/TIFF scans, XLSX, XLS and CSV."
              href="/upload"
              cta="Start an upload"
              primary
            />
            <ActionCard
              index={4}
              icon={ClipboardCheck}
              title="Review queue"
              text="Invoices with low confidence or failed checks wait here for a human decision."
              href="/review"
              cta="Open the queue"
            />
          </div>
        </div>

        <ExampleCard />
      </div>
    </section>
  );
}

function ActionCard({
  index,
  icon: Icon,
  title,
  text,
  href,
  cta,
  primary = false,
}: {
  index: number;
  icon: LucideIcon;
  title: string;
  text: string;
  href: string;
  cta: string;
  primary?: boolean;
}) {
  return (
    <div
      className="card-lift animate-rise flex flex-col gap-3 rounded-2xl border bg-card p-5 shadow-sm"
      style={stagger(index)}
    >
      <span className="icon-chip">
        <Icon className="size-5" strokeWidth={1.75} aria-hidden />
      </span>
      <h2 className="text-base font-bold">{title}</h2>
      <p className="text-sm leading-relaxed text-muted-foreground">{text}</p>
      <Button
        asChild
        variant={primary ? "default" : "outline"}
        className="mt-auto h-10 w-fit rounded-[10px] px-4 font-semibold"
      >
        <Link href={href} className="group/cta">
          {cta}
          <ArrowRight
            className="transition-transform duration-300 ease-settle group-hover/cta:translate-x-0.5"
            strokeWidth={1.75}
            aria-hidden
          />
        </Link>
      </Button>
    </div>
  );
}

/** Illustration of what a processed invoice looks like. Clearly labelled as an example:
 *  no real data is shown before the API serves it. */
function ExampleCard() {
  const fields = [
    { label: "Supplier", value: "ACME Supplies Ltd", page: 1 },
    { label: "Invoice no.", value: "INV-2026-0042", page: 1 },
    { label: "Subtotal", value: "1,000.00 USD", page: 1 },
    { label: "VAT 15%", value: "150.00 USD", page: 1 },
    { label: "Total due", value: "1,150.00 USD", page: 1 },
  ];
  return (
    <div className="animate-rise relative hidden lg:block" style={stagger(5)}>
      <div className="animate-float rounded-3xl border bg-card p-6 shadow-lg">
        <div className="flex items-center justify-between gap-3 border-b pb-4">
          <div className="flex items-center gap-3">
            <span className="icon-chip icon-chip-gold">
              <FileStack className="size-5" strokeWidth={1.75} aria-hidden />
            </span>
            <div>
              <p className="font-bold">invoice_acme.pdf</p>
              <p className="text-xs text-muted-foreground">Example · 1 page · text layer</p>
            </div>
          </div>
          <StatusBadge status="completed" />
        </div>
        <dl className="divide-y">
          {fields.map(({ label, value, page }) => (
            <div key={label} className="flex items-center justify-between gap-4 py-3 text-sm">
              <dt className="text-muted-foreground">{label}</dt>
              <dd className="flex items-center gap-2 font-semibold tabular-nums">
                {value}
                <span className="inline-flex items-center gap-1 rounded-md bg-brand-soft px-1.5 py-0.5 text-[11px] font-medium text-brand-text">
                  <Quote className="size-3" strokeWidth={2} aria-hidden />
                  p.{page}
                </span>
              </dd>
            </div>
          ))}
        </dl>
        <p className="mt-3 flex items-center gap-2 rounded-xl bg-success-soft px-3 py-2.5 text-sm font-medium text-success">
          <BadgeCheck className="size-4" strokeWidth={1.75} aria-hidden />
          Subtotal + VAT = Total
        </p>
      </div>
    </div>
  );
}

const CAPABILITIES: { icon: LucideIcon; title: string; text: string }[] = [
  { icon: FileStack, title: "7 file types", text: "PDF, JPG, PNG, TIFF, XLSX, XLS, CSV" },
  { icon: ScanText, title: "OCR with confidence", text: "Scans cleaned up, scored per page" },
  { icon: Quote, title: "Evidence for every value", text: "Or the field stays empty" },
  { icon: ShieldCheck, title: "Rule-based checks", text: "Totals, VAT, duplicates" },
];

function Capabilities() {
  return (
    <section aria-label="Capabilities" className="relative z-10 -mt-12 px-4 sm:px-6">
      <ul className="mx-auto grid max-w-[82rem] divide-y rounded-2xl border bg-card shadow-md sm:grid-cols-2 sm:divide-y-0 lg:grid-cols-4 lg:divide-x">
        {CAPABILITIES.map(({ icon: Icon, title, text }) => (
          <li key={title} className="flex items-center gap-4 p-5 lg:justify-center">
            <span className="icon-chip">
              <Icon className="size-5" strokeWidth={1.75} aria-hidden />
            </span>
            <div>
              <p className="text-lg leading-tight font-bold">{title}</p>
              <p className="text-sm text-muted-foreground">{text}</p>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

const STEPS: { icon: LucideIcon; title: string; text: string; live: boolean }[] = [
  {
    icon: CloudUpload,
    title: "Ingest",
    text: "Type checked by content, text layer per page, OCR for scans, every sheet of a workbook.",
    live: true,
  },
  {
    icon: ScanText,
    title: "Extract",
    text: "An LLM fills the invoice fields, quoting the source text. No quote, no value.",
    live: false,
  },
  {
    icon: ShieldCheck,
    title: "Validate",
    text: "Deterministic rules recompute totals and VAT and spot duplicates across documents.",
    live: false,
  },
  {
    icon: ClipboardCheck,
    title: "Review",
    text: "Anything uncertain goes to a person, with the evidence highlighted on the page.",
    live: false,
  },
];

function Pipeline() {
  return (
    <section className="bg-surface-soft py-24">
      <div className="mx-auto max-w-[82rem] px-4 sm:px-6">
        <div className="mb-12 max-w-2xl space-y-3">
          <p className="flex items-center gap-3 text-sm font-semibold text-brand-text">
            How it works
            <span aria-hidden className="h-px w-10 origin-left animate-draw bg-current" />
          </p>
          <h2 className="text-3xl font-extrabold text-heading sm:text-4xl">
            From upload to <span className="text-gold-accent">verified</span> data
          </h2>
          <p className="text-muted-foreground">
            Each stage writes an event you can audit later: what ran, how long it took, and
            what it found.
          </p>
        </div>
        <ol className="grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
          {STEPS.map(({ icon: Icon, title, text, live }, i) => (
            <li key={title} className="card-lift flex flex-col gap-3 rounded-xl border bg-card p-6 shadow-sm">
              <div className="flex items-center justify-between">
                <span className="icon-chip">
                  <Icon className="size-5" strokeWidth={1.75} aria-hidden />
                </span>
                <span
                  className={
                    live
                      ? "rounded-full bg-success-soft px-2.5 py-0.5 text-xs font-semibold text-success"
                      : "rounded-full bg-gold-soft px-2.5 py-0.5 text-xs font-semibold text-gold-text"
                  }
                >
                  {live ? "Live" : "In progress"}
                </span>
              </div>
              <h3 className="text-base font-bold">
                <span className="me-1.5 text-ink-faint tabular-nums">0{i + 1}</span>
                {title}
              </h3>
              <p className="text-sm leading-relaxed text-muted-foreground">{text}</p>
            </li>
          ))}
        </ol>
      </div>
    </section>
  );
}
