import type { Metadata } from "next";
import { Suspense } from "react";

import { RequireAuth } from "@/components/auth/require-auth";
import { SearchCenter } from "@/components/search/search-center";
import { PageHeader, PageSkeleton } from "@/components/site/page-shell";

export const metadata: Metadata = { title: "Search" };

export default function SearchPage() {
  return (
    <PageHeader
      title="Search"
      accent="everything"
      description="Find text on any page by its words or its meaning, or find invoices by supplier, number, date and amount."
    >
      <Suspense fallback={<PageSkeleton />}>
        <RequireAuth>
          <SearchCenter />
        </RequireAuth>
      </Suspense>
    </PageHeader>
  );
}
