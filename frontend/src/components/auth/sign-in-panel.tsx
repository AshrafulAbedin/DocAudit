"use client";

import { useState } from "react";

import { FirebaseSignIn } from "@/components/auth/firebase-sign-in";
import { LoginForm } from "@/components/auth/login-form";
import { Skeleton } from "@/components/ui/skeleton";
import { useAuthConfig } from "@/lib/queries";

/**
 * The login card's content: Firebase (Google, email + password, sign-up) when the server
 * has it configured, else DocAudit's own password login. With Firebase on, admin-made
 * password accounts stay reachable behind a small link.
 */
export function SignInPanel() {
  const config = useAuthConfig();
  const [passwordLogin, setPasswordLogin] = useState(false);

  if (config.isPending) {
    return (
      <div className="space-y-5" aria-hidden>
        <Skeleton className="h-12 rounded-full" />
        <Skeleton className="h-16" />
        <Skeleton className="h-16" />
        <Skeleton className="h-11 rounded-full" />
      </div>
    );
  }

  const firebase = config.data?.firebase ?? null;
  if (!firebase) {
    return (
      <div className="space-y-5">
        <LoginForm />
        <p className="text-center text-xs leading-relaxed text-muted-foreground">
          Accounts are created by an administrator.
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-5">
      {passwordLogin ? <LoginForm /> : <FirebaseSignIn config={firebase} />}
      <p className="text-center text-xs text-muted-foreground">
        <button
          type="button"
          onClick={() => setPasswordLogin((on) => !on)}
          className="underline-offset-4 hover:text-foreground hover:underline"
        >
          {passwordLogin ? "Back to Google and email sign-in" : "Sign in with a DocAudit password instead"}
        </button>
      </p>
    </div>
  );
}
