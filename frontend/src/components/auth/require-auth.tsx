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
      <div className="mx-auto max-w-[82rem] px-4 py-16 sm:px-6">
        <h1 className="text-2xl font-bold text-heading">Not available for your role</h1>
        <p className="mt-2 text-muted-foreground">
          This needs the <strong>{role}</strong> role; you are logged in as{" "}
          <strong>{session.user.role}</strong>. Ask an admin to change it.
        </p>
      </div>
    );
  }
  return children;
}
