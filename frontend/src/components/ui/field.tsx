import { ChevronDown, Search } from "lucide-react";
import type { ComponentProps, ReactNode } from "react";

import { cn } from "@/lib/utils";

/** Text input in the shared field style (globals.css `.field`). */
export function Input({ className, ...props }: ComponentProps<"input">) {
  return <input data-slot="input" className={cn("field", className)} {...props} />;
}

/** Search input with the magnifier inside it. */
export function SearchInput({
  className,
  wrapperClassName,
  ...props
}: ComponentProps<"input"> & { wrapperClassName?: string }) {
  return (
    <span className={cn("relative block", wrapperClassName)}>
      <Search
        className="pointer-events-none absolute top-1/2 left-3.5 size-4 -translate-y-1/2 text-ink-faint"
        strokeWidth={1.75}
        aria-hidden
      />
      <input type="search" className={cn("field ps-10", className)} {...props} />
    </span>
  );
}

/** Native <select> (keyboard and mobile pickers for free) dressed like the other fields. */
export function NativeSelect({
  className,
  wrapperClassName,
  children,
  ...props
}: ComponentProps<"select"> & { wrapperClassName?: string }) {
  return (
    <span className={cn("relative inline-block", wrapperClassName)}>
      <select className={cn("field cursor-pointer appearance-none pe-10", className)} {...props}>
        {children}
      </select>
      <ChevronDown
        className="pointer-events-none absolute top-1/2 right-3.5 size-4 -translate-y-1/2 text-ink-faint"
        strokeWidth={1.75}
        aria-hidden
      />
    </span>
  );
}

/** Label + control + optional hint, stacked. */
export function FieldRow({
  label,
  htmlFor,
  hint,
  children,
  className,
}: {
  label: ReactNode;
  htmlFor?: string;
  hint?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("space-y-2", className)}>
      <label htmlFor={htmlFor} className="block text-sm font-medium">
        {label}
      </label>
      {children}
      {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
    </div>
  );
}
