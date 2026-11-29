import type { ReactNode } from "react";

import { Skeleton } from "@/components/ui/skeleton";

/** The frame of a workspace page: a mono eyebrow, an oversized title whose accent word is
 *  marked with the highlighter, a short standfirst, and the page's actions to the right. */
export function PageHeader({
  title,
  accent,
  eyebrow,
  description,
  actions,
  children,
}: {
  title: string;
  accent?: string;
  eyebrow?: string;
  description?: string;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="flex-1">
      <header className="shell stagger grid gap-6 pt-12 pb-10 sm:pt-16 sm:pb-12 lg:grid-cols-[minmax(0,1fr)_auto] lg:items-end">
        <div className="animate-rise min-w-0 space-y-5" style={{ "--i": 0 } as React.CSSProperties}>
          {eyebrow && <p className="eyebrow">{eyebrow}</p>}
          <h1 className="display text-[2.6rem] sm:text-6xl lg:text-[4.25rem]">
            {title} {accent && <span className="marker">{accent}</span>}
          </h1>
          {description && (
            <p className="max-w-2xl text-[1.0625rem] leading-relaxed text-muted-foreground">
              {description}
            </p>
          )}
        </div>
        {actions && (
          <div
            className="animate-rise flex flex-wrap gap-2"
            style={{ "--i": 1 } as React.CSSProperties}
          >
            {actions}
          </div>
        )}
      </header>
      <div className="shell animate-rise pb-24" style={{ animationDelay: "120ms" }}>
        {children}
      </div>
    </section>
  );
}

/** What the server sends for browser-only (logged-in) content. */
export function PageSkeleton() {
  return (
    <div className="space-y-3" aria-hidden>
      <Skeleton className="h-14 w-full rounded-3xl" />
      <Skeleton className="h-14 w-full rounded-3xl" />
      <Skeleton className="h-14 w-2/3 rounded-3xl" />
    </div>
  );
}
