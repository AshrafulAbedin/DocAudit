"use client";

import { ArrowRight } from "lucide-react";
import Link from "next/link";

import { AnimatedNumber } from "@/components/motion/animated-number";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useSession, useStats } from "@/lib/queries";
import { cn } from "@/lib/utils";

/** The overview's live corner: real counts from the API for a logged-in user. */
export function WorkspacePanel() {
  const session = useSession();
  return (
    <aside aria-label="Your workspace" className="surface p-6 sm:p-7">
      {session ? <Counts /> : <LoggedOut />}
    </aside>
  );
}

function LoggedOut() {
  return (
    <div className="space-y-6">
      <p className="eyebrow">Your workspace</p>
      <div className="space-y-2">
        <h2 className="text-2xl font-semibold tracking-[-0.03em]">Pick up where you left off.</h2>
        <p className="text-[0.9375rem] leading-relaxed text-muted-foreground">
          Log in to see what is waiting for review, what failed and what was processed.
        </p>
      </div>
      <Button asChild className="w-full">
        <Link href="/login?next=%2Foverview">Log in</Link>
      </Button>
    </div>
  );
}

function Counts() {
  const stats = useStats();
  const s = stats.data;
  if (stats.isError) {
    return (
      <div className="space-y-2">
        <p className="eyebrow">Your workspace</p>
        <p className="text-sm text-muted-foreground">Counters are unavailable right now.</p>
      </div>
    );
  }
  if (!s) {
    return (
      <div className="space-y-5" aria-hidden>
        <Skeleton className="h-4 w-28 rounded-full" />
        <Skeleton className="h-24 w-full rounded-2xl" />
        <div className="grid grid-cols-3 gap-3">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-16 rounded-2xl" />
          ))}
        </div>
      </div>
    );
  }
  const waiting = s.invoices.by_status.needs_review ?? 0;
  const failed = s.documents.by_status.failed ?? 0;

  if (s.documents.total === 0) {
    return (
      <div className="space-y-5">
        <p className="eyebrow">Your workspace</p>
        <p className="text-2xl font-semibold tracking-[-0.03em]">Nothing here yet.</p>
        <p className="text-[0.9375rem] leading-relaxed text-muted-foreground">
          Drop a PDF, a scan or a spreadsheet into the upload area. Its invoices are read and
          checked, and the counts appear here.
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-5">
      <p className="eyebrow">Your workspace</p>

      <Link
        href="/review"
        className="card-hover group/cta block rounded-2xl border bg-surface-soft p-5"
      >
        <span className="flex items-end justify-between gap-3">
          <span>
            <AnimatedNumber value={waiting} className="display block text-6xl" />
            <span className="mt-2 block text-sm text-muted-foreground">waiting for review</span>
          </span>
          <ArrowRight className="nudge mb-1 size-5 text-muted-foreground" strokeWidth={1.75} aria-hidden />
        </span>
      </Link>

      <ul className="grid grid-cols-3 divide-x rounded-2xl border">
        <Mini label="Documents" value={s.documents.total} href="/documents" />
        <Mini label="Invoices" value={s.invoices.total} href="/search" />
        <Mini label="Failed" value={failed} href="/documents" danger={failed > 0} />
      </ul>
    </div>
  );
}

function Mini({
  label,
  value,
  href,
  danger = false,
}: {
  label: string;
  value: number;
  href: string;
  danger?: boolean;
}) {
  return (
    <li>
      <Link
        href={href}
        className="block px-3 py-3.5 transition-colors hover:bg-surface-hover [li:first-child>&]:rounded-s-2xl [li:last-child>&]:rounded-e-2xl"
      >
        <span className="block text-xs text-muted-foreground">{label}</span>
        <AnimatedNumber
          value={value}
          className={cn("mt-1 block text-xl font-semibold tracking-[-0.03em]", danger && "text-danger")}
        />
      </Link>
    </li>
  );
}
