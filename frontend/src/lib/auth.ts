/**
 * The login session: the API's bearer token and who it belongs to.
 *
 * Kept in sessionStorage: it survives a reload but not closing the tab, and other tabs log
 * in separately. Not an httpOnly cookie because the API authenticates with bearer tokens;
 * the trade-off is that script on this origin could read it, so the app renders no HTML
 * from documents (React escapes all text) and the token lives at most ACCESS_TOKEN_MINUTES.
 */

export type Role = "viewer" | "reviewer" | "admin";
export type SessionUser = { id: string; email: string; role: Role };
export type Session = { token: string; expiresAt: number; user: SessionUser };

const KEY = "docaudit.session";
const RANK: Record<Role, number> = { viewer: 0, reviewer: 1, admin: 2 };
const listeners = new Set<() => void>();
let cachedRaw: string | null = null;
let cachedSession: Session | null = null;

function storage(): Storage | null {
  return typeof window === "undefined" ? null : window.sessionStorage;
}

function emit(): void {
  for (const listener of listeners) listener();
}

/** The current session, or null (none, unreadable, or expired). Stable between changes,
 *  as useSyncExternalStore needs. */
export function getSession(): Session | null {
  const raw = storage()?.getItem(KEY) ?? null;
  if (raw !== cachedRaw) {
    cachedRaw = raw;
    try {
      cachedSession = raw ? (JSON.parse(raw) as Session) : null;
    } catch {
      cachedSession = null;
    }
  }
  if (cachedSession && cachedSession.expiresAt <= Date.now()) return null;
  return cachedSession;
}

export function setSession(token: string, expiresInSeconds: number, user: SessionUser): void {
  const session: Session = { token, expiresAt: Date.now() + expiresInSeconds * 1000, user };
  storage()?.setItem(KEY, JSON.stringify(session));
  emit();
}

export function clearSession(): void {
  storage()?.removeItem(KEY);
  emit();
}

export function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  const onStorage = (event: StorageEvent) => {
    if (event.key === KEY) listener();
  };
  window.addEventListener("storage", onStorage);
  return () => {
    listeners.delete(listener);
    window.removeEventListener("storage", onStorage);
  };
}

export function hasRole(session: Session | null, role: Role): boolean {
  return session !== null && RANK[session.user.role] >= RANK[role];
}

/** Where to go after logging in: only paths on this site (no open redirect). */
export function safeNext(next: string | null): string {
  return next && next.startsWith("/") && !next.startsWith("//") ? next : "/documents";
}
