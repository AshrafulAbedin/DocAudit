import type { Metadata } from "next";
import { Suspense } from "react";

import { RequireAuth } from "@/components/auth/require-auth";
import { InvoiceReview } from "@/components/review/invoice-review";
import { PageSkeleton } from "@/components/site/page-shell";

export const metadata: Metadata = { title: "Review invoice" };

export default function InvoicePage() {
  return (
    <section className="flex-1">
      <div className="mx-auto max-w-[96rem] px-4 py-6 sm:px-6">
        <Suspense fallback={<PageSkeleton />}>
          <RequireAuth>
            <InvoiceReview />
          </RequireAuth>
        </Suspense>
      </div>
    </section>
  );
}
