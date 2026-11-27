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
    <section className="hero-backdrop flex-1">
      <div className="mx-auto flex max-w-[82rem] flex-col items-start gap-6 px-4 py-20 sm:px-6 md:py-28">
        <span className="icon-chip animate-rise" style={{ animationDelay: "0ms" }}>
          <Icon className="size-5" strokeWidth={1.75} aria-hidden />
        </span>
        <h1 className="animate-rise text-4xl font-extrabold text-heading sm:text-5xl" style={{ animationDelay: "70ms" }}>
          {title} <span className="text-gold-accent">{accent}</span>
        </h1>
        <p
          className="animate-rise max-w-2xl text-lg text-muted-foreground"
          style={{ animationDelay: "140ms" }}
        >
          {description}
        </p>
        <p
          className="animate-rise inline-flex items-center gap-2 rounded-full border bg-card px-3 py-1 text-sm font-medium text-muted-foreground shadow-xs"
          style={{ animationDelay: "210ms" }}
        >
          <span aria-hidden className="size-1.5 rounded-full bg-gold" />
          Arrives with {milestone}
        </p>
        <Button asChild variant="outline" className="animate-rise h-10 rounded-[10px]" style={{ animationDelay: "280ms" }}>
          <Link href="/">
            <ArrowLeft strokeWidth={1.75} aria-hidden />
            Back to overview
          </Link>
        </Button>
      </div>
    </section>
  );
}
