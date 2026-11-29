import { afterEach, describe, expect, it, vi } from "vitest";

import { Spring, reducedMotion, run } from "@/lib/motion";

function settle(spring: Spring, seconds = 3, dt = 1 / 60) {
  let peak = spring.x;
  for (let t = 0; t < seconds; t += dt) {
    spring.step(dt);
    peak = Math.max(peak, spring.x);
  }
  return peak;
}

describe("Spring", () => {
  it.each([
    [170, 18],
    [300, 26],
    [520, 24],
  ])("reaches its target and comes to rest (k=%i, d=%i)", (k, d) => {
    const spring = new Spring(0, k, d);
    spring.to = 1;
    settle(spring);
    expect(spring.x).toBeCloseTo(1, 3);
    expect(spring.resting()).toBe(true);
  });

  it("overshoots when underdamped (the release pop)", () => {
    const spring = new Spring(0, 170, 18); // damping ratio 0.69
    spring.to = 1;
    expect(settle(spring)).toBeGreaterThan(1.03);
  });

  it("never passes the target when critically damped (counters)", () => {
    const spring = new Spring(0, 120, 22); // damping ratio 1.0
    spring.to = 500;
    expect(settle(spring)).toBeLessThanOrEqual(500.5);
  });

  it("gives the same result for one long step as for many short ones", () => {
    const coarse = new Spring(0, 300, 20);
    const fine = new Spring(0, 300, 20);
    coarse.to = fine.to = 1;
    coarse.step(0.032); // substeps of <= 8 ms inside
    for (let i = 0; i < 4; i++) fine.step(0.008);
    expect(coarse.x).toBeCloseTo(fine.x, 6);
  });

  it("snap() jumps to the target and stops", () => {
    const spring = new Spring(0);
    spring.to = 3;
    spring.v = 10;
    spring.snap();
    expect(spring.x).toBe(3);
    expect(spring.v).toBe(0);
  });
});

describe("run", () => {
  afterEach(() => vi.useRealTimers());

  it("calls a tick every frame until it returns false", () => {
    vi.useFakeTimers({ toFake: ["requestAnimationFrame", "performance", "setTimeout"] });
    let frames = 0;
    run(() => ++frames < 5);
    vi.advanceTimersByTime(500);
    expect(frames).toBe(5);
  });

  it("stops a tick early with the returned function", () => {
    vi.useFakeTimers({ toFake: ["requestAnimationFrame", "performance", "setTimeout"] });
    let frames = 0;
    const stop = run(() => {
      frames++;
      return true;
    });
    vi.advanceTimersByTime(50);
    stop();
    const seen = frames;
    vi.advanceTimersByTime(500);
    expect(frames).toBe(seen);
  });
});

describe("reducedMotion", () => {
  afterEach(() => vi.restoreAllMocks());

  it.each([true, false])("follows the OS setting (reduce=%s)", (reduce) => {
    vi.spyOn(window, "matchMedia").mockImplementation(
      (query: string) => ({ matches: reduce && query.includes("reduce") }) as MediaQueryList,
    );
    expect(reducedMotion()).toBe(reduce);
  });
});
