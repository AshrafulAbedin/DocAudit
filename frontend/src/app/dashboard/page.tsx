import type { Metadata } from "next";
import { Suspense } from "react";

import { RequireAuth } from "@/components/auth/require-auth";
import { Dashboard } from "@/components/dashboard/dashboard";
import { PageHeader, PageSkeleton } from "@/components/site/page-shell";

export const metadata: Metadata = { title: "Dashboard" };

export default function DashboardPage() {
  return (
    <PageHeader title="Processing" accent="dashboard" description="Counts, processing times and what the checks are finding. Refreshes every 30 seconds.">
      <Suspense fallback={<PageSkeleton />}>
        <RequireAuth>
          <Dashboard />
        </RequireAuth>
      </Suspense>
    </PageHeader>
  );
}
