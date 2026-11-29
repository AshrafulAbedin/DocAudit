"use client";

import { Moon, Sun } from "lucide-react";
import { useTheme } from "next-themes";
import type { MouseEvent } from "react";
import { flushSync } from "react-dom";

import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { reducedMotion } from "@/lib/motion";

type ViewTransitionDocument = Document & {
  startViewTransition?: (update: () => void) => { ready: Promise<void> };
};

/** Light / dark in one click. Where the browser has view transitions, the new theme opens
 *  as a circle from the button (like ink spreading) instead of flashing over at once. */
export function ThemeToggle() {
  const { resolvedTheme, setTheme } = useTheme();

  function handleToggle(event: MouseEvent<HTMLButtonElement>) {
    const next = resolvedTheme === "dark" ? "light" : "dark";
    const doc = document as ViewTransitionDocument;
    if (!doc.startViewTransition || reducedMotion()) {
      setTheme(next);
      return;
    }

    const box = event.currentTarget.getBoundingClientRect();
    const x = box.left + box.width / 2;
    const y = box.top + box.height / 2;
    const radius = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));

    const transition = doc.startViewTransition(() => {
      // Apply the class now (next-themes does it in an effect, after the snapshot).
      const root = document.documentElement;
      root.classList.toggle("dark", next === "dark");
      root.style.colorScheme = next;
      flushSync(() => setTheme(next));
    });
    void transition.ready.then(() => {
      root().animate(
        { clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${radius}px at ${x}px ${y}px)`] },
        {
          duration: 620,
          easing: "cubic-bezier(0.22, 1, 0.36, 1)",
          pseudoElement: "::view-transition-new(root)",
        },
      );
    });
  }

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          type="button"
          variant="outline"
          size="icon-sm"
          onClick={handleToggle}
          aria-label="Toggle theme"
          className="relative overflow-hidden"
        >
          {/* Both icons render and CSS selects by html.dark, avoiding hydration mismatch. */}
          <Moon
            className="rotate-0 scale-100 transition-[rotate,scale] duration-500 ease-spring dark:-rotate-90 dark:scale-0"
            strokeWidth={1.75}
            aria-hidden
          />
          <Sun
            className="absolute rotate-90 scale-0 transition-[rotate,scale] duration-500 ease-spring dark:rotate-0 dark:scale-100"
            strokeWidth={1.75}
            aria-hidden
          />
        </Button>
      </TooltipTrigger>
      <TooltipContent side="bottom">
        <span className="dark:hidden">Switch to dark mode</span>
        <span className="hidden dark:inline">Switch to light mode</span>
      </TooltipContent>
    </Tooltip>
  );
}

const root = () => document.documentElement;
