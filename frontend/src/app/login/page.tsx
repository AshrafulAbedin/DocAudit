import { ShieldCheck } from "lucide-react";
import type { Metadata } from "next";
import { Suspense } from "react";

import { LoginForm } from "@/components/auth/login-form";

export const metadata: Metadata = { title: "Log in" };

export default function LoginPage() {
  return (
    <section className="hero-backdrop flex-1">
      <div className="mx-auto flex max-w-md flex-col gap-6 px-4 py-16 sm:py-24">
        <span className="icon-chip animate-rise">
          <ShieldCheck className="size-5" strokeWidth={1.75} aria-hidden />
        </span>
        <div className="animate-rise space-y-2" style={{ animationDelay: "70ms" }}>
          <h1 className="text-3xl font-extrabold text-heading">
            Log in to <span className="text-gold-accent">DocAudit</span>
          </h1>
          <p className="text-muted-foreground">
            Accounts are created by an administrator. There is no sign-up.
          </p>
        </div>
        <div
          className="animate-rise rounded-2xl border bg-card p-6 shadow-sm"
          style={{ animationDelay: "140ms" }}
        >
          <Suspense fallback={<div className="h-64" aria-hidden />}>
            <LoginForm />
          </Suspense>
        </div>
      </div>
    </section>
  );
}
