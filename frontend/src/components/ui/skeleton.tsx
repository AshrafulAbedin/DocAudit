import { cn } from "cn"

/** Loading placeholder with a slow sheen (globals.css `.skeleton`). */
function Skeleton({ className, ...props }: React.ComponentProps<"div">) {
  return <div data-slot="skeleton" aria-hidden className={cn("skeleton", className)} {...props} />
}

export { Skeleton }
