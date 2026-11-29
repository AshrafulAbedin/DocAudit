import type { Metadata, Viewport } from "next";
import { Geist, Geist_Mono } from "next/font/google";

import { Providers } from "@/components/providers";

import "./globals.css";

// Geist and Geist Mono (SIL OFL), variable fonts: every weight from one file each.
const geist = Geist({ variable: "--font-geist", subsets: ["latin"], display: "swap" });
const geistMono = Geist_Mono({ variable: "--font-geist-mono", subsets: ["latin"], display: "swap" });

export const metadata: Metadata = {
  title: { default: "DocAudit", template: "%s · DocAudit" },
  description:
    "Invoice document intelligence: ingest PDFs, scans and spreadsheets, extract fields with evidence, validate the numbers.",
};

export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#f5f4ef" },
    { media: "(prefers-color-scheme: dark)", color: "#0d0d0c" },
  ],
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    // suppressHydrationWarning: next-themes sets the theme class before React hydrates.
    <html
      lang="en"
      className={`${geist.variable} ${geistMono.variable} h-full`}
      suppressHydrationWarning
    >
      <body className="flex min-h-full flex-col">
        <div className="ambient" aria-hidden>
          <span />
          <span />
          <span />
        </div>
        <Providers>
          <a
            href="#main"
            className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-50 focus:rounded-full focus:border focus:bg-card focus:px-4 focus:py-2"
          >
            Skip to content
          </a>
          {/* header, <main id="main"> and footer come from the (public) / (workspace) layouts */}
          {children}
        </Providers>
      </body>
    </html>
  );
}
