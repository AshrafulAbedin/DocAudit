import type { DocumentStatus } from "@/lib/api";
import { cn } from "@/lib/utils";

type Tone = "success" | "warning" | "danger" | "info";

/** Every status the API can return (the type is generated from its OpenAPI schema, so a
 *  new backend status fails the type check here until it gets a label and a tone). */
export const STATUS_STYLE: Record<DocumentStatus, { label: string; tone: Tone; active: boolean }> = {
  queued: { label: "Queued", tone: "info", active: true },
  ingesting: { label: "Reading file", tone: "info", active: true },
  ocr: { label: "Running OCR", tone: "info", active: true },
  extracting: { label: "Extracting", tone: "info", active: true },
  validating: { label: "Validating", tone: "info", active: true },
  completed: { label: "Completed", tone: "success", active: false },
  needs_review: { label: "Needs review", tone: "warning", active: false },
  failed: { label: "Failed", tone: "danger", active: false },
};

const TONE_CLASSES: Record<Tone, string> = {
  success: "bg-success-soft text-success",
  warning: "bg-warning-soft text-warning",
  danger: "bg-danger-soft text-danger",
  info: "bg-info-soft text-info",
};

export function StatusBadge({ status, className }: { status: DocumentStatus; className?: string }) {
  const { label, tone, active } = STATUS_STYLE[status];
  return (
    <span
      data-tone={tone}
      className={cn(
        "inline-flex h-7 w-fit items-center gap-2 rounded-full px-3 text-xs font-medium whitespace-nowrap",
        TONE_CLASSES[tone],
        className,
      )}
    >
      <span
        aria-hidden
        className={cn("size-1.5 rounded-full bg-current", active && "animate-pulse-ring")}
      />
      {label}
    </span>
  );
}
