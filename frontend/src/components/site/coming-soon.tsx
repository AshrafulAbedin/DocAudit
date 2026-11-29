import { ArrowLeft, type LucideIcon } from "lucide-react";
import Link from "next/link";

import { Button } from "@/components/ui/button";

/** Placeholder for workspace pages whose backend endpoints don't exist yet. Says so
 *  plainly instead of showing invented data. */
export function ComingSoon({
  icon: Icon,
  title,
  accent,
  description,
  milestone,
}: {
  icon: LucideIcon;
  title: string;
  accent: string;
  description: string;
  milestone: string;
}) {
  return (
    <section className="shell stagger flex flex-1 flex-col items-start gap-7 py-20 md:py-28">
      <span
        className="animate-rise inline-flex size-12 items-center justify-center rounded-2xl border bg-card"
        style={{ "--i": 0 } as React.CSSProperties}
      >
        <Icon className="size-5" strokeWidth={1.75} aria-hidden />
      </span>
      <h1
        className="display animate-rise text-5xl sm:text-7xl"
        style={{ "--i": 1 } as React.CSSProperties}
      >
        {title} <span className="marker">{accent}</span>
      </h1>
      <p
        className="animate-rise max-w-2xl text-lg leading-relaxed text-muted-foreground"
        style={{ "--i": 2 } as React.CSSProperties}
      >
        {description}
      </p>
      <p
        className="eyebrow animate-rise rounded-full border bg-card px-3.5 py-1.5"
        style={{ "--i": 3 } as React.CSSProperties}
      >
        Arrives with {milestone}
      </p>
      <Button
        asChild
        variant="outline"
        className="animate-rise"
        style={{ "--i": 4 } as React.CSSProperties}
      >
        <Link href="/overview">
          <ArrowLeft strokeWidth={1.75} aria-hidden />
          Back to overview
        </Link>
      </Button>
    </section>
  );
}
