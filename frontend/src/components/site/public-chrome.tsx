"use client";

import { ArrowRight, ArrowUpRight } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { ApiStatus } from "@/components/site/api-status";
import { Logo } from "@/components/site/logo";
import { ThemeToggle } from "@/components/site/theme-toggle";
import { Button } from "@/components/ui/button";
import { useSession } from "@/lib/queries";

const GITHUB_URL = "https://github.com/AshrafulAbedin";

const MANUAL_LINKS = [
  { href: "/#how", label: "How it works" },
  { href: "/#why", label: "Capabilities & audit trail" },
  { href: "/login", label: "Sign in to workspace" },
] as const;

/** Header of the public pages (landing, sign-in): the logo, the theme, one action. No
 *  workspace navigation: that is for people who are signed in. */
export function PublicHeader() {
  const session = useSession();
  const onLogin = usePathname() === "/login";

  return (
    <header className="glass sticky top-0 z-40 border-b">
      <div className="shell flex h-[4.5rem] items-center gap-3">
        <Logo />
        <div className="ms-auto flex items-center gap-2">
          <ThemeToggle />
          {session ? (
            <Button asChild size="sm" className="group/cta">
              <Link href="/overview">
                Open workspace
                <ArrowRight className="nudge" strokeWidth={1.75} aria-hidden />
              </Link>
            </Button>
          ) : (
            !onLogin && (
              <Button asChild size="sm">
                <Link href="/login">Sign in</Link>
              </Button>
            )
          )}
        </div>
      </div>
    </header>
  );
}

export function PublicFooter() {
  return (
    <footer className="mt-auto border-t border-border/70">
      <div className="shell space-y-8 py-12 text-sm text-muted-foreground">
        <div className="grid gap-8 md:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)_auto] md:items-start">
          <div className="space-y-3">
            <Logo />
            <p className="max-w-md leading-relaxed">
              Automated invoice, payment voucher, and delivery challan intelligence—combining
              English &amp; Bangla OCR, evidence-backed extraction, deterministic validation, and
              cross-document reconciliation.
            </p>
          </div>

          <div className="space-y-3">
            <p className="eyebrow">Manuals</p>
            <nav aria-label="Manuals and documentation" className="flex flex-col gap-2">
              {MANUAL_LINKS.map((link) => (
                <Link
                  key={link.href}
                  href={link.href}
                  className="w-fit transition-colors hover:text-foreground"
                >
                  {link.label}
                </Link>
              ))}
            </nav>
            <p className="font-mono text-xs text-muted-foreground/80">
              Formats: PDF · JPG / PNG / TIFF · XLSX / XLS / CSV
            </p>
          </div>

          <div className="space-y-3 md:text-right">
            <p className="eyebrow">Credits</p>
            <div className="flex flex-col gap-2 md:items-end">
              <a
                href={GITHUB_URL}
                target="_blank"
                rel="noopener noreferrer"
                className="group inline-flex items-center gap-2 font-medium text-foreground transition-colors hover:opacity-80"
              >
                <svg viewBox="0 0 24 24" aria-hidden className="size-4 fill-current">
                  <path d="M12 .5C5.65.5.5 5.65.5 12c0 5.08 3.29 9.39 7.86 10.91.58.11.79-.25.79-.56 0-.28-.01-1.02-.02-2-3.2.7-3.88-1.54-3.88-1.54-.52-1.33-1.28-1.69-1.28-1.69-1.05-.72.08-.7.08-.7 1.16.08 1.77 1.19 1.77 1.19 1.03 1.76 2.7 1.25 3.36.96.1-.75.4-1.25.73-1.54-2.55-.29-5.24-1.28-5.24-5.69 0-1.26.45-2.29 1.19-3.09-.12-.29-.52-1.46.11-3.05 0 0 .97-.31 3.18 1.18a11.1 11.1 0 0 1 5.79 0c2.2-1.49 3.17-1.18 3.17-1.18.63 1.59.23 2.76.11 3.05.74.8 1.19 1.83 1.19 3.09 0 4.42-2.69 5.39-5.26 5.68.41.36.78 1.06.78 2.14 0 1.54-.01 2.79-.01 3.17 0 .31.21.68.8.56A11.51 11.51 0 0 0 23.5 12C23.5 5.65 18.35.5 12 .5Z" />
                </svg>
                <span>Ashraful Abedin</span>
                <ArrowUpRight
                  className="size-3.5 text-muted-foreground transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5"
                  strokeWidth={1.75}
                  aria-hidden
                />
              </a>
              <span className="font-mono text-xs text-muted-foreground">
                github.com/AshrafulAbedin
              </span>
              <span className="text-xs text-muted-foreground/80">MIT License · Open Source</span>
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border/60 pt-6 text-xs">
          <p>&copy; 2026 DocAudit. Invoice &amp; Challan Document Intelligence.</p>
          <ApiStatus />
        </div>
      </div>
    </footer>
  );
}
