"use client";

import { ArrowRight } from "lucide-react";
import Link from "next/link";
import type { CSSProperties } from "react";

import { AnimatedNumber } from "@/components/motion/animated-number";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError } from "@/lib/api";
import { useStats } from "@/lib/queries";
import { cn } from "@/lib/utils";

function seconds(ms: number | null): string {
  return ms === null ? "—" : ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
}

const stagger = (i: number) => ({ "--i": i }) as CSSProperties;

export function Dashboard() {
  const stats = useStats();
  if (stats.isError) {
    return (
      <p role="alert" className="rounded-3xl bg-danger-soft px-5 py-4 text-danger">
        {stats.error instanceof ApiError ? stats.error.message : "Counters unavailable."}
      </p>
    );
  }
  const s = stats.data;
  if (!s) {
    return (
      <div className="grid gap-4 md:grid-cols-4" aria-hidden>
        <Skeleton className="h-72 rounded-3xl md:col-span-2 md:row-span-2" />
        {[0, 1, 2, 3].map((i) => (
          <Skeleton key={i} className="h-34 rounded-3xl" />
        ))}
      </div>
    );
  }

  const docs = s.documents.by_status;
  const waiting = s.invoices.by_status.needs_review ?? 0;
  const failed = docs.failed ?? 0;
  const issues = Object.entries(s.open_issues_by_rule).sort(([, a], [, b]) => b - a);
  const most = Math.max(1, ...issues.map(([, n]) => n));

  return (
    <div className="space-y-12">
      <div className="stagger grid gap-4 md:grid-cols-4">
        {/* Lead tile: the number a reviewer acts on. */}
        <Link
          href="/review"
          style={stagger(0)}
          className="card-hover group/cta surface animate-rise flex flex-col justify-between gap-12 p-7 sm:p-9 md:col-span-2 md:row-span-2"
        >
          <span className="flex items-center justify-between">
            <span className="eyebrow">Waiting for review</span>
            <ArrowRight className="nudge size-5 text-muted-foreground" strokeWidth={1.75} aria-hidden />
          </span>
          <span>
            <AnimatedNumber value={waiting} className="display block text-8xl sm:text-9xl" />
            <span className="mt-4 block max-w-xs leading-relaxed text-muted-foreground">
              {waiting === 0
                ? "Nothing needs a person right now."
                : "invoices with a failed check or an unproven value. Oldest first."}
            </span>
          </span>
        </Link>

        <Tile index={1} label="Documents" value={s.documents.total} href="/documents" />
        <Tile index={2} label="Invoices" value={s.invoices.total} href="/search" />
        <Tile
          index={3}
          label="Failed documents"
          value={failed}
          href="/documents"
          tone={failed > 0 ? "danger" : undefined}
        />
        <Tile
          index={4}
          label="Success rate"
          value={s.success_rate === null ? null : Math.round(s.success_rate * 1000) / 10}
          decimals={1}
          suffix="%"
        />
      </div>

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.6fr)]">
        <section aria-labelledby="processing-title" className="surface p-7 sm:p-8">
          <h2 id="processing-title" className="mb-6 text-2xl font-semibold tracking-[-0.03em]">
            Processing
          </h2>
          <dl className="divide-y">
            <Row label="Average time" value={seconds(s.processing_ms.avg)} />
            <Row label="Median (p50)" value={seconds(s.processing_ms.p50)} />
            <Row label="Slowest 5% (p95)" value={seconds(s.processing_ms.p95)} />
            <Row label="LLM tokens used" value={s.llm_tokens.toLocaleString("en")} />
            <Row label="Comparisons run" value={String(s.cross_verifications)} />
          </dl>
        </section>

        <section aria-labelledby="issues-title" className="surface p-7 sm:p-8">
          <h2 id="issues-title" className="mb-6 text-2xl font-semibold tracking-[-0.03em]">
            Open issues by check
          </h2>
          {issues.length === 0 ? (
            <div className="rounded-2xl bg-surface-soft px-6 py-10">
              <p className="text-lg font-medium">
                No open issues. <span className="marker">Every check passes.</span>
              </p>
            </div>
          ) : (
            <ul className="space-y-1">
              {issues.map(([code, count], i) => (
                <li key={code}>
                  <Link
                    href={`/review?rule=${encodeURIComponent(code)}`}
                    className="grid grid-cols-[minmax(0,1fr)_3rem] items-center gap-x-4 gap-y-2 rounded-xl px-3 py-2.5 text-sm transition-colors hover:bg-surface-hover sm:grid-cols-[13rem_minmax(0,1fr)_3rem]"
                  >
                    <span className="truncate font-medium">
                      {code.replaceAll("_", " ").toLowerCase()}
                    </span>
                    <span
                      className="col-span-2 row-start-2 h-2 overflow-hidden rounded-full bg-muted sm:col-span-1 sm:row-start-auto"
                      aria-hidden
                    >
                      <span
                        className="block h-full origin-left animate-draw rounded-full bg-foreground"
                        style={{ width: `${(count / most) * 100}%`, animationDelay: `${150 + i * 60}ms` }}
                      />
                    </span>
                    <span className="text-right font-mono tabular-nums">{count}</span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  );
}

function Tile({
  index,
  label,
  value,
  href,
  suffix = "",
  decimals = 0,
  tone,
}: {
  index: number;
  label: string;
  value: number | null;
  href?: string;
  suffix?: string;
  decimals?: number;
  tone?: "danger";
}) {
  const body = (
    <>
      <span className="eyebrow">{label}</span>
      {value === null ? (
        <span className="display block text-5xl text-ink-faint">—</span>
      ) : (
        <AnimatedNumber
          value={value}
          decimals={decimals}
          format={(n) => `${n.toFixed(decimals)}${suffix}`}
          className={cn("display block text-5xl", tone === "danger" && "text-danger")}
        />
      )}
    </>
  );
  const className = "surface animate-rise flex flex-col justify-between gap-8 p-6 sm:p-7";
  return href ? (
    <Link href={href} style={stagger(index)} className={cn("card-hover", className)}>
      {body}
    </Link>
  ) : (
    <div style={stagger(index)} className={className}>
      {body}
    </div>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-3 text-[0.9375rem]">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="font-mono text-sm tabular-nums">{value}</dd>
    </div>
  );
}
