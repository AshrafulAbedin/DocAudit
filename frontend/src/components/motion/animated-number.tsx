"use client";

import { useEffect, useRef, useState } from "react";

import { Spring, reducedMotion, run } from "@/lib/motion";
import { cn } from "@/lib/utils";

const formatCount = (n: number) => n.toLocaleString("en");

/**
 * A count that runs up to its value (and on to the next one when it changes) on a
 * critically damped spring: fast at first, settling without passing the number, since a
 * counter that overshoots reads as a wrong value.
 *
 * Screen readers get the final value only, never the frames in between.
 */
export function AnimatedNumber({
  value,
  decimals = 0,
  format = formatCount,
  className,
}: {
  value: number;
  /** Precision of the frames in between (the final frame is always `value`). */
  decimals?: number;
  format?: (n: number) => string;
  className?: string;
}) {
  const [frame, setFrame] = useState(0);
  const [calm] = useState(reducedMotion);
  const spring = useRef<Spring | null>(null);
  const shown = calm ? value : frame;

  useEffect(() => {
    if (calm) return;
    const s = (spring.current ??= new Spring(0, 120, 22));
    s.to = value;
    return run((dt) => {
      s.step(dt);
      const done = s.resting(0.4);
      if (done) s.snap();
      const factor = 10 ** decimals;
      setFrame(done ? value : Math.round(s.x * factor) / factor);
      return !done;
    });
  }, [value, decimals, calm]);

  return (
    <span className={cn("tabular-nums", className)}>
      <span aria-hidden>{format(shown)}</span>
      <span className="sr-only">{format(value)}</span>
    </span>
  );
}
