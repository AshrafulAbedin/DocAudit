/**
 * Springs for UI motion: squash on press, overshoot on release, a sliding pill that
 * stretches with its speed, counters that settle on their value.
 *
 * The integrator is the one sakuga-vfx uses (github.com/finktheartist/sakuga-vfx, MIT):
 * semi-implicit Euler in 8 ms substeps, mass 1, frame time clamped so a stalled tab doesn't
 * fling things. DocAudit uses it far more quietly (a few percent of squash, no drawn
 * effects), and switches it off entirely for `prefers-reduced-motion`.
 */
export class Spring {
  x: number;
  v = 0;
  to: number;
  k: number;
  d: number;

  /** `k` stiffness, `d` damping. Damping ratio d / (2·√k): below 1 overshoots. */
  constructor(x = 0, k = 300, d = 20) {
    this.x = x;
    this.to = x;
    this.k = k;
    this.d = d;
  }

  step(dt: number): void {
    for (let n = Math.max(1, Math.ceil(dt / 0.008)), h = dt / n; n > 0; n--) {
      this.v += (-this.k * (this.x - this.to) - this.d * this.v) * h;
      this.x += this.v * h;
    }
  }

  /** Close enough to its target, and slow enough, to stop drawing. */
  resting(epsilon = 1e-3): boolean {
    return Math.abs(this.x - this.to) < epsilon && Math.abs(this.v) < epsilon * 10;
  }

  /** Jump to the target (first placement, reduced motion). */
  snap(): void {
    this.x = this.to;
    this.v = 0;
  }
}

/** One animation frame of work; return false when finished. `dt` in seconds. */
export type Tick = (dt: number) => boolean;

const ticks = new Set<Tick>();
let frame: number | null = null;
let last = 0;

const now = () => (typeof performance !== "undefined" ? performance.now() : Date.now());
const schedule = (fn: (time: number) => void): number =>
  typeof requestAnimationFrame === "function"
    ? requestAnimationFrame(fn)
    : (setTimeout(() => fn(now()), 16) as unknown as number);

function loop(time: number) {
  const dt = Math.min(0.034, Math.max(0, (time - last) / 1000) || 1 / 60);
  last = time;
  for (const tick of [...ticks]) {
    if (!tick(dt)) ticks.delete(tick);
  }
  frame = ticks.size > 0 ? schedule(loop) : null;
}

/** Run `tick` every frame until it returns false. One shared loop, idle when nothing moves.
 *  Returns a function that stops it early. */
export function run(tick: Tick): () => void {
  ticks.add(tick);
  if (frame === null) {
    last = now();
    frame = schedule(loop);
  }
  return () => {
    ticks.delete(tick);
  };
}

/** The OS asks for less motion. Read live, so changing the setting applies at once. */
export function reducedMotion(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}
