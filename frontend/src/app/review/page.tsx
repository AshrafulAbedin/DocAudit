import { ClipboardCheck } from "lucide-react";
import type { Metadata } from "next";

import { ComingSoon } from "@/components/site/coming-soon";

export const metadata: Metadata = { title: "Review" };

export default function ReviewPage() {
  return (
    <ComingSoon
      icon={ClipboardCheck}
      title="Review"
      accent="queue"
      description="Invoices with low OCR confidence, missing evidence or failed checks, with the source page and the evidence highlighted side by side."
      milestone="Day 4"
    />
  );
}
