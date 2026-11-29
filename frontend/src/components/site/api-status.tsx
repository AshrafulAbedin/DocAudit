"use client";

import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useApiHealth } from "@/lib/queries";
import { cn } from "@/lib/utils";

/** Live API reachability: a dot (pulsing while online) and a short label. */
export function ApiStatus({ className }: { className?: string }) {
  const { isPending, isError, data } = useApiHealth();
  const online = !isPending && !isError && data?.status === "ok";

  const label = isPending ? "Checking API…" : online ? "API online" : "API offline";
  const hint = isPending
    ? "Contacting the DocAudit API"
    : online
      ? "The processing API is reachable. Checked every 30 seconds."
      : "The processing API is not reachable. Uploads and results are unavailable.";

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span
          role="status"
          aria-live="polite"
          className={cn(
            "inline-flex h-8 items-center gap-2 rounded-full border bg-card px-3 font-mono text-[0.6875rem] tracking-[0.08em] text-muted-foreground uppercase",
            className,
          )}
        >
          <span
            aria-hidden
            className={cn(
              "size-1.5 rounded-full",
              isPending && "bg-current opacity-50",
              online && "animate-pulse-ring bg-success text-success",
              !isPending && !online && "bg-danger",
            )}
          />
          {label}
        </span>
      </TooltipTrigger>
      <TooltipContent side="top">{hint}</TooltipContent>
    </Tooltip>
  );
}
