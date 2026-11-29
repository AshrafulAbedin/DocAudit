import type { Metadata } from "next";
import { Suspense } from "react";

import { RequireAuth } from "@/components/auth/require-auth";
import { DocumentsTable } from "@/components/documents/documents-table";
import { PageHeader, PageSkeleton } from "@/components/site/page-shell";

export const metadata: Metadata = { title: "Documents" };

export default function DocumentsPage() {
  return (
    <PageHeader
      title="Every"
      accent="document"
      description="Everything uploaded, newest first. The list refreshes by itself while files are being processed."
    >
      <Suspense fallback={<PageSkeleton />}>
        <RequireAuth>
          <DocumentsTable />
        </RequireAuth>
      </Suspense>
    </PageHeader>
  );
}
