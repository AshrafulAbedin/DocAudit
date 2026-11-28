import { afterEach, describe, expect, it, vi } from "vitest";

import { clearSession, getSession, hasRole, safeNext, setSession, subscribe } from "./auth";
import { formatMoney } from "./format";

const user = { id: "u1", email: "rev@example.com", role: "reviewer" as const };

afterEach(() => {
  clearSession();
  vi.useRealTimers();
});

describe("session", () => {
  it("is stored for the tab and read back", () => {
    setSession("token-1", 3600, user);
    expect(getSession()).toMatchObject({ token: "token-1", user });
    expect(window.sessionStorage.getItem("docaudit.session")).toContain("token-1");
  });

  it("returns the same object until it changes (useSyncExternalStore needs that)", () => {
    setSession("token-1", 3600, user);
    expect(getSession()).toBe(getSession());
  });

  it("expires", () => {
    vi.useFakeTimers();
    setSession("token-1", 60, user);
    vi.advanceTimersByTime(61_000);
    expect(getSession()).toBeNull();
  });

  it("notifies subscribers on login and logout", () => {
    const listener = vi.fn();
    const unsubscribe = subscribe(listener);
    setSession("token-1", 60, user);
    clearSession();
    unsubscribe();
    setSession("token-2", 60, user);
    expect(listener).toHaveBeenCalledTimes(2);
  });

  it("ignores a corrupted entry", () => {
    window.sessionStorage.setItem("docaudit.session", "{not json");
    expect(getSession()).toBeNull();
  });
});

describe("roles", () => {
  it.each([
    ["viewer", "viewer", true],
    ["viewer", "reviewer", false],
    ["reviewer", "reviewer", true],
    ["admin", "reviewer", true],
  ] as const)("%s has %s: %s", (role, required, expected) => {
    setSession("t", 60, { ...user, role });
    expect(hasRole(getSession(), required)).toBe(expected);
  });

  it("nobody logged in has no role", () => {
    expect(hasRole(null, "viewer")).toBe(false);
  });
});

describe("safeNext", () => {
  it.each([
    ["/upload", "/upload"],
    ["/documents/abc?x=1", "/documents/abc?x=1"],
    [null, "/documents"],
    ["https://evil.example", "/documents"],
    ["//evil.example", "/documents"],
    ["javascript:alert(1)", "/documents"],
  ])("%s -> %s", (next, expected) => {
    expect(safeNext(next)).toBe(expected);
  });
});

describe("formatMoney", () => {
  it.each([
    ["1150.00", null, "1,150.00"],
    ["1234567.50", "USD", "1,234,567.50 USD"],
    ["-150.00", "BDT", "-150.00 BDT"],
    ["0.0012", null, "0.0012"],
    ["999", null, "999"],
    ["123456789012345.6789", null, "123,456,789,012,345.6789"], // exact, no float
    [null, null, "—"],
  ])("%s %s -> %s", (amount, currency, expected) => {
    expect(formatMoney(amount, currency)).toBe(expected);
  });
});
