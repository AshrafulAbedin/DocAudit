import type { Metadata } from "next";
import { Suspense } from "react";

import { RequireAuth } from "@/components/auth/require-auth";
import { ReviewQueue } from "@/components/review/review-queue";
import { PageHeader, PageSkeleton } from "@/components/site/page-shell";

export const metadata: Metadata = { title: "Review" };

export default function ReviewPage() {
  return (
    <PageHeader
      title="Review"
      accent="queue"
      description="Invoices with a failed check or an unproven value. Open one to see the page, the evidence and the issue, then correct it or mark it reviewed."
    >
      <Suspense fallback={<PageSkeleton />}>
        <RequireAuth>
          <ReviewQueue />
        </RequireAuth>
      </Suspense>
    </PageHeader>
  );
}
