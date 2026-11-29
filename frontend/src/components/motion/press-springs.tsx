"use client";

import { useEffect } from "react";

import { Spring, reducedMotion, run } from "@/lib/motion";

/**
 * Press feedback for anything marked `data-press`: it squashes a little under the pointer
 * (flatter and wider, like something soft), then springs back past its size and settles.
 *
 * One delegated listener for the whole page instead of a hook per button, so server
 * components, `asChild` links and plain elements all get it from an attribute alone.
 * `data-press="soft"` for large surfaces (cards, the drop zone) squashes less.
 *
 * It writes the individual `scale` property, which composes with any `transform` or
 * `translate` the element already has, and clears it when the spring is at rest.
 */
const DEPTH = { default: 0.07, soft: 0.022 } as const;
const SPREAD = 0.45; // horizontal bulge per unit of vertical squash

type Press = { squash: Spring; pop: Spring; stop: (() => void) | null; pressed: boolean };

const presses = new WeakMap<HTMLElement, Press>();

function stateOf(el: HTMLElement): Press {
  let press = presses.get(el);
  if (!press) {
    press = {
      squash: new Spring(1, 520, 24), // firm: follows the finger quickly
      pop: new Spring(1, 380, 15), // loose: the overshoot on release
      stop: null,
      pressed: false,
    };
    presses.set(el, press);
  }
  return press;
}

function animate(el: HTMLElement, press: Press) {
  if (press.stop) return;
  press.stop = run((dt) => {
    press.squash.step(dt);
    press.pop.step(dt);
    const y = press.squash.x;
    const p = press.pop.x;
    const still = press.squash.resting() && press.pop.resting();
    el.style.scale = still ? "" : `${((1 + (1 - y) * SPREAD) * p).toFixed(4)} ${(y * p).toFixed(4)}`;
    if (still) press.stop = null;
    return !still;
  });
}

function target(event: Event): HTMLElement | null {
  const el = (event.target as Element | null)?.closest?.("[data-press]");
  if (!(el instanceof HTMLElement)) return null;
  if (el.matches(":disabled, [aria-disabled='true']")) return null;
  return el;
}

/** Press down: squash. Exported for tests. */
export function pressDown(el: HTMLElement) {
  if (reducedMotion()) return;
  const press = stateOf(el);
  const depth = el.dataset.press === "soft" ? DEPTH.soft : DEPTH.default;
  press.pressed = true;
  press.squash.to = 1 - depth;
  animate(el, press);
}

/** Release: spring back and kick the pop past full size. `cancelled` skips the kick. */
export function pressUp(el: HTMLElement, cancelled = false) {
  const press = presses.get(el);
  if (!press?.pressed) return;
  press.pressed = false;
  press.squash.to = 1;
  if (!cancelled && !reducedMotion()) {
    press.pop.v += el.dataset.press === "soft" ? 0.35 : 0.9;
  }
  animate(el, press);
}

const isActivationKey = (event: KeyboardEvent) => event.key === "Enter" || event.key === " ";

export function PressSprings() {
  useEffect(() => {
    const down = (event: PointerEvent) => {
      if (event.button > 0) return; // primary button / touch / pen only
      const el = target(event);
      if (el) pressDown(el);
    };
    const up = (event: PointerEvent) => {
      const el = target(event);
      if (el) pressUp(el);
    };
    const cancel = (event: Event) => {
      const el = target(event);
      if (!el) return;
      // pointerout/focusout also fire when moving onto the element's own icon or label
      const into = (event as PointerEvent | FocusEvent).relatedTarget;
      if (into instanceof Node && el.contains(into)) return;
      pressUp(el, true);
    };
    const keyDown = (event: KeyboardEvent) => {
      if (!isActivationKey(event) || event.repeat) return;
      const el = target(event);
      if (el) pressDown(el);
    };
    const keyUp = (event: KeyboardEvent) => {
      if (!isActivationKey(event)) return;
      const el = target(event);
      if (el) pressUp(el);
    };

    document.addEventListener("pointerdown", down, { passive: true });
    document.addEventListener("pointerup", up, { passive: true });
    document.addEventListener("pointercancel", cancel, { passive: true });
    document.addEventListener("pointerout", cancel, { passive: true });
    document.addEventListener("keydown", keyDown);
    document.addEventListener("keyup", keyUp);
    document.addEventListener("focusout", cancel);
    return () => {
      document.removeEventListener("pointerdown", down);
      document.removeEventListener("pointerup", up);
      document.removeEventListener("pointercancel", cancel);
      document.removeEventListener("pointerout", cancel);
      document.removeEventListener("keydown", keyDown);
      document.removeEventListener("keyup", keyUp);
      document.removeEventListener("focusout", cancel);
    };
  }, []);
  return null;
}
