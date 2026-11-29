import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AnimatedNumber } from "@/components/motion/animated-number";
import { PressSprings } from "@/components/motion/press-springs";
import { Segmented } from "@/components/ui/segmented";

function setReducedMotion(reduce: boolean) {
  vi.spyOn(window, "matchMedia").mockImplementation(
    (query: string) =>
      ({
        matches: reduce && query.includes("reduce"),
        media: query,
        addEventListener: () => {},
        removeEventListener: () => {},
      }) as unknown as MediaQueryList,
  );
}

/** "1.0315 0.9300" -> [1.0315, 0.93] */
const scaleOf = (el: HTMLElement) => el.style.scale.split(" ").map(Number);

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["requestAnimationFrame", "performance", "setTimeout"] });
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("PressSprings", () => {
  it("squashes a pressed element and settles back to no inline scale", () => {
    setReducedMotion(false);
    render(
      <>
        <PressSprings />
        <button data-press="">Save</button>
      </>,
    );
    const button = screen.getByRole("button", { name: "Save" });

    fireEvent.pointerDown(button);
    act(() => vi.advanceTimersByTime(120));
    const [sx, sy] = scaleOf(button);
    expect(sy).toBeLessThan(1); // flatter
    expect(sx).toBeGreaterThan(1); // and wider

    fireEvent.pointerUp(button);
    act(() => vi.advanceTimersByTime(3000));
    expect(button.style.scale).toBe("");
  });

  it("does nothing with reduced motion", () => {
    setReducedMotion(true);
    render(
      <>
        <PressSprings />
        <button data-press="">Reduced</button>
      </>,
    );
    const button = screen.getByRole("button", { name: "Reduced" });
    fireEvent.pointerDown(button);
    act(() => vi.advanceTimersByTime(120));
    expect(button.style.scale).toBe("");
  });

  it("ignores disabled and unmarked elements", () => {
    setReducedMotion(false);
    render(
      <>
        <PressSprings />
        <button data-press="" disabled>
          Disabled
        </button>
        <button>Plain</button>
      </>,
    );
    for (const name of ["Disabled", "Plain"]) {
      const button = screen.getByRole("button", { name });
      fireEvent.pointerDown(button);
      act(() => vi.advanceTimersByTime(120));
      expect(button.style.scale).toBe("");
    }
  });
});

describe("AnimatedNumber", () => {
  it("counts up to the value; screen readers only get the final value", () => {
    setReducedMotion(false);
    const { container } = render(<AnimatedNumber value={1250} />);
    expect(screen.getByText("1,250")).toHaveClass("sr-only");
    const visible = container.querySelector("[aria-hidden]")!;
    expect(visible.textContent).toBe("0");

    act(() => vi.advanceTimersByTime(150));
    const midway = Number(visible.textContent!.replace(/,/g, ""));
    expect(midway).toBeGreaterThan(0);
    expect(midway).toBeLessThan(1250);

    act(() => vi.advanceTimersByTime(3000));
    expect(visible.textContent).toBe("1,250");
  });

  it("shows the value at once with reduced motion", () => {
    setReducedMotion(true);
    const { container } = render(<AnimatedNumber value={42} />);
    expect(container.querySelector("[aria-hidden]")!.textContent).toBe("42");
  });

  it("ends exactly on a decimal value", () => {
    setReducedMotion(false);
    const { container } = render(
      <AnimatedNumber value={97.3} decimals={1} format={(n) => `${n.toFixed(1)}%`} />,
    );
    act(() => vi.advanceTimersByTime(3000));
    expect(container.querySelector("[aria-hidden]")!.textContent).toBe("97.3%");
  });
});

describe("Segmented", () => {
  function Modes({ kind }: { kind: "radio" | "tabs" | "toggle" }) {
    const [value, setValue] = useState<"a" | "b">("a");
    return (
      <Segmented
        kind={kind}
        label="Mode"
        value={value}
        onChange={setValue}
        options={[
          { value: "a", label: "Alpha" },
          { value: "b", label: "Beta" },
        ]}
      />
    );
  }

  it("is a radiogroup that moves the selection", async () => {
    vi.useRealTimers();
    const user = userEvent.setup();
    render(<Modes kind="radio" />);
    expect(screen.getByRole("radiogroup", { name: "Mode" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Alpha" })).toHaveAttribute("aria-checked", "true");
    await user.click(screen.getByRole("radio", { name: "Beta" }));
    expect(screen.getByRole("radio", { name: "Beta" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("radio", { name: "Beta" })).toHaveAttribute("data-active", "true");
    expect(screen.getByRole("radio", { name: "Alpha" })).toHaveAttribute("aria-checked", "false");
  });

  it.each([
    ["tabs", "tablist", "tab", "aria-selected"],
    ["toggle", "group", "button", "aria-pressed"],
  ] as const)("as %s: %s of %s with %s", (kind, groupRole, itemRole, attribute) => {
    render(<Modes kind={kind} />);
    expect(screen.getByRole(groupRole, { name: "Mode" })).toBeInTheDocument();
    expect(screen.getByRole(itemRole, { name: "Alpha" })).toHaveAttribute(attribute, "true");
    expect(screen.getByRole(itemRole, { name: "Beta" })).toHaveAttribute(attribute, "false");
  });
});
