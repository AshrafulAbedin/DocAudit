import type { Metadata } from "next";
import { Suspense } from "react";

import { RequireAuth } from "@/components/auth/require-auth";
import { PageHeader, PageSkeleton } from "@/components/site/page-shell";
import { UploadCenter } from "@/components/upload/upload-center";

export const metadata: Metadata = { title: "Upload" };

export default function UploadPage() {
  return (
    <PageHeader
      title="Upload"
      accent="documents"
      description="Each file is checked, stored and sent through the pipeline on its own: read, OCR where needed, extracted, validated."
    >
      <Suspense fallback={<PageSkeleton />}>
        <RequireAuth role="reviewer">
          <UploadCenter />
        </RequireAuth>
      </Suspense>
    </PageHeader>
  );
}
