import { reducedMotion } from "@/lib/motion";

/**
 * Drawn effects from sakuga-vfx (vendored in src/vendor/sakuga-vfx, MIT), kept for the few
 * moments that deserve a beat: a batch finished uploading, an invoice saved, an invoice
 * marked reviewed. Everything else in the UI only uses springs (lib/motion.ts).
 *
 * The core draws on one fixed canvas over the page (pointer-events: none) and is loaded
 * on first use, in the browser only. Its palette is swapped for DocAudit's: ink outlines,
 * white fill, highlighter-green shading. Reduced motion: nothing is drawn.
 */

type Point = { x: number; y: number; w: number; h: number };
type SakugaFX = {
  P: { fill: string; shade: string; line: string; accent: string; ink: string };
  later: (ms: number, f: () => void) => void;
  burst: (x: number, y: number, o?: { r?: number; spikes?: number; life?: number }) => void;
  donut: (x: number, y: number, o?: { r?: number; vx?: number; vy?: number; life?: number }) => void;
  puff: (x: number, y: number, o?: { n?: number; size?: number; vx?: number; vy?: number; life?: number }) => void;
  kira: (x: number, y: number, o?: { r?: number; life?: number }) => void;
  ticks: (x: number, y: number, o?: { n?: number; r?: number; len?: number; dir?: number; life?: number }) => void;
  shards: (x: number, y: number, o?: { n?: number; speed?: number; size?: number; life?: number }) => void;
};

declare global {
  interface Window {
    SakugaFX?: SakugaFX;
  }
}

const PALETTE = {
  light: { fill: "#ffffff", shade: "#d7f264", line: "#141413", accent: "#c3e24a", ink: "#141413" },
  dark: { fill: "#f6f5f1", shade: "#c7e45a", line: "#0b0b0d", accent: "#d9f26a", ink: "#0b0b0d" },
};

let loading: Promise<SakugaFX | null> | null = null;

function canDraw(): boolean {
  if (typeof window === "undefined" || reducedMotion()) return false;
  return !/jsdom/i.test(navigator.userAgent); // tests: jsdom has no canvas
}

function load(): Promise<SakugaFX | null> {
  loading ??= import("@/vendor/sakuga-vfx/core.js")
    .then(() => window.SakugaFX ?? null)
    .catch(() => null); // an effect is never worth an error
  return loading;
}

async function withFx(el: Element | null | undefined, play: (fx: SakugaFX, p: Point) => void) {
  if (!el || !canDraw()) return;
  // Measure now: the element may be re-rendered away (a saved form remounts) before the
  // effects code has loaded. Page coordinates, so the effect scrolls with the page.
  const box = el.getBoundingClientRect();
  const point = {
    x: box.left + scrollX + box.width / 2,
    y: box.top + scrollY + box.height / 2,
    w: box.width,
    h: box.height,
  };
  const fx = await load();
  if (!fx) return;
  Object.assign(fx.P, document.documentElement.classList.contains("dark") ? PALETTE.dark : PALETTE.light);
  play(fx, point);
}

/** A batch finished uploading: impact burst, smoke rings rolling off the corners, a glint. */
export function fxUploaded(el: Element | null | undefined) {
  void withFx(el, (fx, { x, y, w, h }) => {
    fx.burst(x, y, { r: Math.min(56, h * 1.1), spikes: 12 });
    const corners: [number, number, number][] = [
      [x - w / 2, y - h / 2, -1],
      [x + w / 2, y - h / 2, 1],
      [x + w / 2, y + h / 2, 1],
    ];
    corners.forEach(([cx, cy, dir], i) =>
      fx.later(i * 90, () => fx.donut(cx, cy, { r: 14, vx: dir * 34, vy: -42, life: 0.9 })),
    );
    fx.later(380, () => fx.kira(x + w / 2 + 8, y - h / 2 - 6, { r: 10 }));
  });
}

/** An invoice marked reviewed: a burst, crystal chips thrown up, a glint. */
export function fxReviewed(el: Element | null | undefined) {
  void withFx(el, (fx, { x, y, h }) => {
    fx.burst(x, y, { r: Math.min(50, h * 1.05), spikes: 11 });
    fx.shards(x, y - h / 2, { n: 7, speed: 200, size: 5 });
    fx.later(360, () => fx.kira(x, y - h, { r: 11 }));
  });
}

/** Changes saved: three accent wedges point at the button and a small puff settles. */
export function fxSaved(el: Element | null | undefined) {
  void withFx(el, (fx, { x, y, w, h }) => {
    fx.ticks(x + w / 2 - 4, y - h / 2 + 4, { n: 3, r: 10, len: 10, dir: -0.8 });
    fx.puff(x - w / 2 + 6, y + h / 2 - 2, { n: 4, size: 8, vx: -10, vy: -8, life: 0.6 });
  });
}
