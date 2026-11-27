import { Search } from "lucide-react";
import type { Metadata } from "next";

import { ComingSoon } from "@/components/site/coming-soon";

export const metadata: Metadata = { title: "Search" };

export default function SearchPage() {
  return (
    <ComingSoon
      icon={Search}
      title="Search"
      accent="your invoices"
      description="Find invoices by supplier, number or amount, or ask in plain words and get semantically similar documents."
      milestone="Day 3"
    />
  );
}
