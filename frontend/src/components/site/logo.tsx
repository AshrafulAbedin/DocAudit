import { ScanSearch } from "lucide-react";
import Link from "next/link";

import { cn } from "@/lib/utils";

/** DocAudit wordmark: our own mark (not Rizq's), in the brand + gold palette. */
export function Logo({ inverted = false, className }: { inverted?: boolean; className?: string }) {
  return (
    <Link
      href="/"
      aria-label="DocAudit home"
      className={cn("group inline-flex items-center gap-2.5 rounded-lg outline-offset-4", className)}
    >
      <span
        className={cn(
          "inline-flex size-9 items-center justify-center rounded-[0.7rem] transition-transform duration-400 ease-settle group-hover:-rotate-6",
          inverted ? "bg-white/10 text-white" : "bg-brand text-on-brand",
        )}
      >
        <ScanSearch className="size-5" strokeWidth={1.75} aria-hidden />
      </span>
      <span className="text-lg font-extrabold tracking-tight">
        <span className={inverted ? "text-white" : "text-foreground"}>Doc</span>
        <span className={inverted ? "text-[#dfbc76]" : "text-gold-text dark:text-gold"}>Audit</span>
      </span>
    </Link>
  );
}
