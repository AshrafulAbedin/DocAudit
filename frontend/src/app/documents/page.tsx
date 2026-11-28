import { CloudUpload } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";

import { RequireAuth } from "@/components/auth/require-auth";
import { DocumentsTable } from "@/components/documents/documents-table";
import { PageHeader, PageSkeleton } from "@/components/site/page-shell";
import { Button } from "@/components/ui/button";

export const metadata: Metadata = { title: "Documents" };

export default function DocumentsPage() {
  return (
    <PageHeader
      title="Every"
      accent="document"
      description="Everything uploaded, newest first. The list refreshes by itself while files are being processed."
      actions={
        <Button asChild className="h-10 rounded-[10px] px-4 font-semibold">
          <Link href="/upload">
            <CloudUpload strokeWidth={1.75} aria-hidden />
            Upload
          </Link>
        </Button>
      }
    >
      <Suspense fallback={<PageSkeleton />}>
        <RequireAuth>
          <DocumentsTable />
        </RequireAuth>
      </Suspense>
    </PageHeader>
  );
}
