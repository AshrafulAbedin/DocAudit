"use client";

import type { ReactNode } from "react";

import { useSlidingIndicator } from "@/components/motion/use-sliding-indicator";
import { cn } from "@/lib/utils";

export type SegmentedOption<T extends string> = {
  value: T;
  label: ReactNode;
  title?: string;
};

/**
 * A row of mutually exclusive options with a pill that slides (and stretches) to the
 * chosen one. `kind` sets the semantics:
 * - "radio": a radiogroup (a mode, a filter);
 * - "tabs": a tablist that switches what is shown below;
 * - "toggle": buttons with aria-pressed (a filter bar, as before).
 */
export function Segmented<T extends string>({
  options,
  value,
  onChange,
  label,
  kind = "radio",
  size = "default",
  className,
}: {
  options: readonly SegmentedOption<T>[];
  value: T;
  onChange: (value: T) => void;
  label: string;
  kind?: "radio" | "tabs" | "toggle";
  size?: "default" | "sm";
  className?: string;
}) {
  const { container, indicator } = useSlidingIndicator(value);
  const groupRole = kind === "radio" ? "radiogroup" : kind === "tabs" ? "tablist" : "group";

  return (
    <div
      ref={container}
      role={groupRole}
      aria-label={label}
      className={cn(
        "glass relative inline-flex max-w-full items-center gap-0.5 overflow-x-auto rounded-full border p-1 [scrollbar-width:none] [&:not([data-ready])>[data-active=true]]:bg-primary",
        className,
      )}
    >
      <span
        ref={indicator}
        aria-hidden
        className="pointer-events-none absolute left-0 rounded-full bg-primary opacity-0"
      />
      {options.map((option) => {
        const active = option.value === value;
        const a11y =
          kind === "radio"
            ? { role: "radio", "aria-checked": active }
            : kind === "tabs"
              ? { role: "tab", "aria-selected": active }
              : { "aria-pressed": active };
        return (
          <button
            key={option.value}
            type="button"
            {...a11y}
            title={option.title}
            data-active={active}
            data-press=""
            onClick={() => onChange(option.value)}
            className={cn(
              "relative z-10 inline-flex shrink-0 items-center gap-1.5 rounded-full font-medium whitespace-nowrap transition-colors duration-200",
              size === "sm" ? "h-8 px-3 text-[0.8125rem]" : "h-9 px-4 text-sm",
              active
                ? "text-primary-foreground"
                : "text-muted-foreground hover:text-foreground",
            )}
          >
            {option.label}
          </button>
        );
      })}
    </div>
  );
}
