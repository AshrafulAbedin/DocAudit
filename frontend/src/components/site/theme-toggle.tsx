"use client";

import { Moon, Sun } from "lucide-react";
import { useTheme } from "next-themes";

import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

export function ThemeToggle() {
  const { resolvedTheme, setTheme } = useTheme();

  function handleToggle() {
    setTheme(resolvedTheme === "dark" ? "light" : "dark");
  }

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          type="button"
          variant="outline"
          size="icon"
          onClick={handleToggle}
          aria-label="Toggle theme"
          className="relative size-10 rounded-full border-border bg-surface-soft/70 text-foreground hover:bg-surface-hover dark:border-border dark:bg-surface-soft dark:hover:bg-surface-hover"
        >
          {/* Both icons render and CSS selects by html.dark, avoiding hydration mismatch. */}
          <Moon
            className="size-[1.15rem] rotate-0 scale-100 transition-transform duration-200 dark:-rotate-90 dark:scale-0"
            strokeWidth={1.75}
            aria-hidden
          />
          <Sun
            className="absolute size-[1.15rem] rotate-90 scale-0 text-gold transition-transform duration-200 dark:rotate-0 dark:scale-100"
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
