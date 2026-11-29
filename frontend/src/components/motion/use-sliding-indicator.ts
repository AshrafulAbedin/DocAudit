"use client";

import { useEffect, useLayoutEffect, useRef } from "react";

import { Spring, reducedMotion, run } from "@/lib/motion";

// useLayoutEffect warns during server rendering; the indicator is placed in the browser only.
const useIsoLayoutEffect = typeof window === "undefined" ? useEffect : useLayoutEffect;

/**
 * A pill that slides to the active option of a group (segmented controls, tabs, the main
 * nav). It travels on a spring and stretches with its speed, then lands with a small
 * overshoot, so a jump across the group reads as one motion.
 *
 * Mark the active option with `data-active="true"`; give the container `position:
 * relative`. `activeKey` is whatever identifies the selection (re-measures when it changes).
 */
export function useSlidingIndicator<C extends HTMLElement = HTMLDivElement>(
  activeKey: string | null,
) {
  const container = useRef<C>(null);
  const indicator = useRef<HTMLSpanElement>(null);
  const springs = useRef<{ x: Spring; w: Spring; stop: (() => void) | null } | null>(null);
  const placed = useRef(false);

  useIsoLayoutEffect(() => {
    const box = container.current;
    const pill = indicator.current;
    if (!box || !pill) return;

    const paint = () => {
      const s = springs.current;
      if (!s) return;
      // up to 28px longer while moving fast, centred on where it is
      const stretch = Math.min(28, Math.abs(s.x.v) * 0.018);
      pill.style.translate = `${(s.x.x - stretch / 2).toFixed(2)}px 0`;
      pill.style.width = `${(s.w.x + stretch).toFixed(2)}px`;
    };

    const measure = (animated: boolean) => {
      const active = box.querySelector<HTMLElement>('[data-active="true"]');
      if (!active) {
        pill.style.opacity = "0";
        box.removeAttribute("data-ready");
        placed.current = false;
        return;
      }
      pill.style.opacity = "1";
      // until this is set, CSS paints the active option itself (server render, no JS yet)
      box.setAttribute("data-ready", "");
      pill.style.top = `${active.offsetTop}px`;
      pill.style.height = `${active.offsetHeight}px`;
      const s = (springs.current ??= {
        x: new Spring(active.offsetLeft, 340, 27),
        w: new Spring(active.offsetWidth, 340, 27),
        stop: null,
      });
      s.x.to = active.offsetLeft;
      s.w.to = active.offsetWidth;
      if (!animated || !placed.current || reducedMotion()) {
        s.x.snap();
        s.w.snap();
        placed.current = true;
        paint();
        return;
      }
      s.stop ??= run((dt) => {
        s.x.step(dt);
        s.w.step(dt);
        paint();
        const done = s.x.resting(0.05) && s.w.resting(0.05);
        if (done) {
          s.x.snap();
          s.w.snap();
          paint();
          s.stop = null;
        }
        return !done;
      });
    };

    measure(true);
    // Fonts loading, the window resizing, labels changing: re-place without animating.
    const observer =
      typeof ResizeObserver === "function" ? new ResizeObserver(() => measure(false)) : null;
    observer?.observe(box);
    return () => observer?.disconnect();
  }, [activeKey]);

  useEffect(
    () => () => {
      springs.current?.stop?.();
    },
    [],
  );

  return { container, indicator };
}
