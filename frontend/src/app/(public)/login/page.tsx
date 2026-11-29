import type { Metadata } from "next";
import { Suspense } from "react";

import { SignInPanel } from "@/components/auth/sign-in-panel";
import { WorkflowReel } from "@/components/auth/workflow-reel";
import { Skeleton } from "@/components/ui/skeleton";

export const metadata: Metadata = { title: "Log in" };

export default function LoginPage() {
  return (
    <section className="shell stagger grid flex-1 items-center gap-12 py-12 sm:py-16 lg:grid-cols-[minmax(0,1fr)_25rem] lg:gap-16">
      <div className="animate-rise space-y-8" style={{ "--i": 0 } as React.CSSProperties}>
        <h1 className="display text-[2.75rem] sm:text-6xl">
          <span className="text-muted-foreground">Sign in to</span>{" "}
          <span className="text-foreground">Doc</span>
          <span className="marker">Audit</span>
        </h1>
        <WorkflowReel className="max-w-xl" />
      </div>
      <div
        className="surface animate-rise p-6 sm:p-8"
        style={{ "--i": 1 } as React.CSSProperties}
      >
        <Suspense fallback={<Skeleton className="h-80" />}>
          <SignInPanel />
        </Suspense>
      </div>
    </section>
  );
}
