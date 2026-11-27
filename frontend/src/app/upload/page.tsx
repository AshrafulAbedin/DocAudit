import { CloudUpload } from "lucide-react";
import type { Metadata } from "next";

import { ComingSoon } from "@/components/site/coming-soon";

export const metadata: Metadata = { title: "Upload" };

export default function UploadPage() {
  return (
    <ComingSoon
      icon={CloudUpload}
      title="Upload"
      accent="documents"
      description="Drag and drop a batch of PDFs, scans and spreadsheets and watch each file move through the pipeline with its own progress bar."
      milestone="Day 3"
    />
  );
}
