"use client";

import Link from "next/link";

import { ApiError } from "@/lib/api";
import { useStats } from "@/lib/queries";

function seconds(ms: number | null): string {
  return ms === null ? "—" : ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
}

export function Dashboard() {
  const stats = useStats();
  if (stats.isError) {
    return (
      <p role="alert" className="rounded-xl bg-danger-soft px-4 py-3 text-danger">
        {stats.error instanceof ApiError ? stats.error.message : "Counters unavailable."}
      </p>
    );
  }
  const s = stats.data;
  if (!s) return <div className="h-64 animate-pulse rounded-2xl bg-muted" />;

  const docs = s.documents.by_status;
  const tiles = [
    { label: "Documents", value: s.documents.total, href: "/documents" },
    { label: "Invoices", value: s.invoices.total, href: "/search" },
    {
      label: "Waiting for review",
      value: s.invoices.by_status.needs_review ?? 0,
      href: "/review",
      accent: true,
    },
    { label: "Failed documents", value: docs.failed ?? 0, href: "/documents" },
  ];
  const issues = Object.entries(s.open_issues_by_rule);
  const most = Math.max(1, ...issues.map(([, n]) => n));

  return (
    <div className="space-y-6">
      <div className="stagger grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {tiles.map((tile, i) => (
          <Link
            key={tile.label}
            href={tile.href}
            style={{ "--i": i } as React.CSSProperties}
            className="card-lift animate-rise rounded-2xl border bg-card p-5 shadow-xs"
          >
            <p className={tile.accent ? "text-3xl font-extrabold text-gold-accent" : "text-3xl font-extrabold text-heading"}>
              {tile.value.toLocaleString("en")}
            </p>
            <p className="text-sm font-semibold text-muted-foreground">{tile.label}</p>
          </Link>
        ))}
      </div>

      <div className="grid gap-4 lg:grid-cols-3">
        <section className="rounded-2xl border bg-card p-5 shadow-xs">
          <h2 className="mb-3 font-bold text-heading">Processing</h2>
          <dl className="space-y-2 text-sm">
            <Row label="Success rate" value={s.success_rate === null ? "—" : `${(s.success_rate * 100).toFixed(1)}%`} />
            <Row label="Average time" value={seconds(s.processing_ms.avg)} />
            <Row label="Median (p50)" value={seconds(s.processing_ms.p50)} />
            <Row label="Slowest 5% (p95)" value={seconds(s.processing_ms.p95)} />
            <Row label="LLM tokens used" value={s.llm_tokens.toLocaleString("en")} />
            <Row label="Comparisons run" value={String(s.cross_verifications)} />
          </dl>
        </section>

        <section className="rounded-2xl border bg-card p-5 shadow-xs lg:col-span-2">
          <h2 className="mb-3 font-bold text-heading">Open issues by check</h2>
          {issues.length === 0 ? (
            <p className="text-sm text-muted-foreground">No open issues.</p>
          ) : (
            <ul className="space-y-2">
              {issues.map(([code, count]) => (
                <li key={code}>
                  <Link
                    href={`/review`}
                    className="grid grid-cols-[12rem_1fr_3rem] items-center gap-3 text-sm hover:text-brand-text"
                  >
                    <span className="truncate font-semibold">{code.replaceAll("_", " ").toLowerCase()}</span>
                    <span className="h-2.5 overflow-hidden rounded-full bg-muted" aria-hidden>
                      <span
                        className="block h-full rounded-full bg-brand"
                        style={{ width: `${(count / most) * 100}%` }}
                      />
                    </span>
                    <span className="text-right tabular-nums">{count}</span>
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

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex justify-between gap-3">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="font-semibold tabular-nums">{value}</dd>
    </div>
  );
}
