import { FileStack } from "lucide-react";
import type { Metadata } from "next";

import { ComingSoon } from "@/components/site/coming-soon";

export const metadata: Metadata = { title: "Documents" };

export default function DocumentsPage() {
  return (
    <ComingSoon
      icon={FileStack}
      title="Every"
      accent="document"
      description="Browse everything you uploaded with its status, filter by type or outcome, and open any document to see its pages and extracted fields."
      milestone="Day 3"
    />
  );
}
