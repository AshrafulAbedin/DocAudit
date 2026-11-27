import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useTheme } from "next-themes";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { TooltipProvider } from "@/components/ui/tooltip";

import { ThemeToggle } from "./theme-toggle";

vi.mock("next-themes", () => ({
  useTheme: vi.fn(),
}));

function renderToggle() {
  return render(
    <TooltipProvider>
      <ThemeToggle />
    </TooltipProvider>,
  );
}

describe("ThemeToggle", () => {
  const setTheme = vi.fn();

  beforeEach(() => {
    setTheme.mockReset();
  });

  it("switches to dark mode on click when currently light", async () => {
    vi.mocked(useTheme).mockReturnValue({
      theme: "light",
      resolvedTheme: "light",
      setTheme,
      themes: ["light", "dark"],
    });

    const user = userEvent.setup();
    renderToggle();

    await user.click(screen.getByRole("button", { name: "Toggle theme" }));

    expect(setTheme).toHaveBeenCalledExactlyOnceWith("dark");
  });

  it("switches to light mode on click when currently dark", async () => {
    vi.mocked(useTheme).mockReturnValue({
      theme: "dark",
      resolvedTheme: "dark",
      setTheme,
      themes: ["light", "dark"],
    });

    const user = userEvent.setup();
    renderToggle();

    await user.click(screen.getByRole("button", { name: "Toggle theme" }));

    expect(setTheme).toHaveBeenCalledExactlyOnceWith("light");
  });

  it("uses resolvedTheme when theme is set to system", async () => {
    vi.mocked(useTheme).mockReturnValue({
      theme: "system",
      resolvedTheme: "dark",
      setTheme,
      themes: ["light", "dark", "system"],
    });

    const user = userEvent.setup();
    renderToggle();

    await user.click(screen.getByRole("button", { name: "Toggle theme" }));

    expect(setTheme).toHaveBeenCalledExactlyOnceWith("light");
  });
});
