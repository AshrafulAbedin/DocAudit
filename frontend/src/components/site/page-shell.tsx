import type { ReactNode } from "react";

import { Skeleton } from "@/components/ui/skeleton";

/** The frame of a workspace page: title (with the gold accent word) and content. */
export function PageHeader({
  title,
  accent,
  description,
  actions,
  children,
}: {
  title: string;
  accent?: string;
  description?: string;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="flex-1">
      <div className="hero-backdrop border-b">
        <div className="mx-auto flex max-w-[82rem] flex-wrap items-end gap-4 px-4 py-10 sm:px-6">
          <div className="animate-rise min-w-0 flex-1 space-y-2">
            <h1 className="text-3xl font-extrabold text-heading sm:text-4xl">
              {title} {accent && <span className="text-gold-accent">{accent}</span>}
            </h1>
            {description && <p className="max-w-3xl text-muted-foreground">{description}</p>}
          </div>
          {actions}
        </div>
      </div>
      <div className="mx-auto max-w-[82rem] px-4 py-8 sm:px-6">{children}</div>
    </section>
  );
}

/** What the server sends for browser-only (logged-in) content. */
export function PageSkeleton() {
  return (
    <div className="space-y-3" aria-hidden>
      <Skeleton className="h-12 w-full rounded-xl" />
      <Skeleton className="h-12 w-full rounded-xl" />
      <Skeleton className="h-12 w-2/3 rounded-xl" />
    </div>
  );
}
