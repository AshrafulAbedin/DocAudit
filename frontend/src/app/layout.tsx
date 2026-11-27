import type { Metadata, Viewport } from "next";
import { Cairo } from "next/font/google";

import { Providers } from "@/components/providers";
import { SiteFooter } from "@/components/site/site-footer";
import { SiteHeader } from "@/components/site/site-header";

import "./globals.css";

// Cairo (SIL OFL), the typeface of the reference design. Variable font: all weights.
const cairo = Cairo({ variable: "--font-cairo", subsets: ["latin"], display: "swap" });

export const metadata: Metadata = {
  title: { default: "DocAudit", template: "%s · DocAudit" },
  description:
    "Invoice document intelligence: ingest PDFs, scans and spreadsheets, extract fields with evidence, validate the numbers.",
};

export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#0d4638" },
    { media: "(prefers-color-scheme: dark)", color: "#0a0a0a" },
  ],
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    // suppressHydrationWarning: next-themes sets the theme class before React hydrates.
    <html lang="en" className={`${cairo.variable} h-full`} suppressHydrationWarning>
      <body className="flex min-h-full flex-col">
        <Providers>
          <a
            href="#main"
            className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-50 focus:rounded-lg focus:bg-card focus:px-4 focus:py-2 focus:shadow-md"
          >
            Skip to content
          </a>
          <SiteHeader />
          <main id="main" className="flex flex-1 flex-col">
            {children}
          </main>
          <SiteFooter />
        </Providers>
      </body>
    </html>
  );
}
