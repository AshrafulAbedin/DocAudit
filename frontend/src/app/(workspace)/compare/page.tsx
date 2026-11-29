import type { Metadata } from "next";
import { Suspense } from "react";

import { RequireAuth } from "@/components/auth/require-auth";
import { CompareCenter } from "@/components/crossverify/compare-center";
import { PageHeader, PageSkeleton } from "@/components/site/page-shell";

export const metadata: Metadata = { title: "Compare" };

export default function ComparePage() {
  return (
    <PageHeader
      title="Compare"
      accent="documents"
      description="Match the invoices of two documents (PDF to PDF, or PDF to an Excel export) and see every amount, date or number that differs."
    >
      <Suspense fallback={<PageSkeleton />}>
        <RequireAuth>
          <CompareCenter />
        </RequireAuth>
      </Suspense>
    </PageHeader>
  );
}
