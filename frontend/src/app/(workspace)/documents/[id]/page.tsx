import type { Metadata } from "next";
import { Suspense } from "react";

import { RequireAuth } from "@/components/auth/require-auth";
import { DocumentView } from "@/components/documents/document-view";
import { PageHeader, PageSkeleton } from "@/components/site/page-shell";

export const metadata: Metadata = { title: "Document" };

export default function DocumentPage() {
  return (
    <PageHeader title="Document" accent="details">
      <Suspense fallback={<PageSkeleton />}>
        <RequireAuth>
          <DocumentView />
        </RequireAuth>
      </Suspense>
    </PageHeader>
  );
}
