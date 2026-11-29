"use client";

import { usePathname, useRouter } from "next/navigation";
import { use, useEffect, type ReactNode } from "react";
import { browser } from "react-dom";

import { hasRole, type Role } from "@/lib/auth";
import { useSession } from "@/lib/queries";

/**
 * Shows its children only to a logged-in user (with at least `role`); otherwise sends them
 * to /login and back here afterwards. Reads sessionStorage, so it renders in the browser
 * only: wrap it in <Suspense> (the fallback is what the server sends).
 */
export function RequireAuth({ children, role = "viewer" }: { children: ReactNode; role?: Role }) {
  use(browser("The login session is stored in sessionStorage."));
  const session = useSession();
  const router = useRouter();
  const pathname = usePathname();

  useEffect(() => {
    if (session === null) {
      router.replace(`/login?next=${encodeURIComponent(pathname)}`);
    }
  }, [session, router, pathname]);

  if (session === null) return null;
  if (!hasRole(session, role)) {
    return (
      <div className="surface max-w-2xl space-y-4 p-8 sm:p-10">
        <p className="eyebrow">Access</p>
        <h2 className="display text-3xl sm:text-4xl">Not available for your role.</h2>
        <p className="leading-relaxed text-muted-foreground">
          This needs the <strong>{role}</strong> role; you are logged in as{" "}
          <strong>{session.user.role}</strong>. Ask an admin to change it.
        </p>
      </div>
    );
  }
  return children;
}
