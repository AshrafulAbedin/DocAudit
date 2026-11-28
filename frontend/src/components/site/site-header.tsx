"use client";

import { ArrowRight, Menu } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Suspense } from "react";

import { UserMenu } from "@/components/auth/user-menu";
import { ApiStatus } from "@/components/site/api-status";
import { Logo } from "@/components/site/logo";
import { NAV_ITEMS, isActive } from "@/components/site/nav";
import { ThemeToggle } from "@/components/site/theme-toggle";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { cn } from "@/lib/utils";

/** Thin brand strip + sticky header (docs/UI_STYLE.md "Components").
 *
 *  The current page's highlight needs the URL, which dynamic routes (/documents/[id]) only
 *  know at request time: the links render inside <Suspense>, and the fallback is the same
 *  links without a highlight, so nothing moves when it streams in. */
export function SiteHeader() {
  return (
    <header className="sticky top-0 z-40">
      <div className="bg-[#0d4638] text-white/85 dark:border-b dark:border-border dark:bg-[#050505]">
        <div className="mx-auto flex h-9 max-w-[82rem] items-center justify-between px-4 sm:px-6">
          <span className="text-[13px]">Invoice document intelligence</span>
          <ApiStatus />
        </div>
      </div>

      <div className="border-b bg-card/85 backdrop-blur-md supports-[backdrop-filter]:bg-card/75">
        <div className="mx-auto flex h-[4.5rem] max-w-[82rem] items-center gap-6 px-4 sm:px-6">
          <Logo />

          <nav aria-label="Main" className="hidden flex-1 items-center gap-1 md:flex">
            <Suspense fallback={<NavLinks pathname={null} />}>
              <CurrentNavLinks />
            </Suspense>
          </nav>

          <div className="ms-auto flex items-center gap-1.5 md:ms-0">
            <ThemeToggle />
            <Suspense fallback={null}>
              <UserMenu />
            </Suspense>
            <Button asChild className="hidden h-10 rounded-[10px] px-4 font-semibold sm:inline-flex">
              <Link href="/upload" className="group/cta">
                Upload documents
                <ArrowRight
                  className="transition-transform duration-300 ease-settle group-hover/cta:translate-x-0.5"
                  strokeWidth={1.75}
                  aria-hidden
                />
              </Link>
            </Button>

            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="ghost" size="icon" className="md:hidden" aria-label="Open menu">
                  <Menu strokeWidth={1.75} aria-hidden />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="min-w-48">
                <Suspense fallback={<MobileNavItems pathname={null} />}>
                  <CurrentMobileNavItems />
                </Suspense>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        </div>
      </div>
    </header>
  );
}

function CurrentNavLinks() {
  return <NavLinks pathname={usePathname()} />;
}

function CurrentMobileNavItems() {
  return <MobileNavItems pathname={usePathname()} />;
}

function NavLinks({ pathname }: { pathname: string | null }) {
  return NAV_ITEMS.map(({ href, label, icon: Icon }) => {
    const active = pathname !== null && isActive(pathname, href);
    return (
      <Link
        key={href}
        href={href}
        aria-current={active ? "page" : undefined}
        className={cn(
          "relative inline-flex h-10 items-center gap-2 rounded-lg px-3 text-[15px] font-medium transition-colors duration-150",
          active
            ? "text-brand-text"
            : "text-muted-foreground hover:bg-surface-hover hover:text-brand-text",
        )}
      >
        <Icon className="size-[1.1rem]" strokeWidth={1.75} aria-hidden />
        {label}
        {active && (
          <span
            aria-hidden
            className="absolute inset-x-3 -bottom-[15px] h-[3px] origin-left animate-draw rounded-t bg-brand"
          />
        )}
      </Link>
    );
  });
}

function MobileNavItems({ pathname }: { pathname: string | null }) {
  return NAV_ITEMS.map(({ href, label, icon: Icon }) => (
    <DropdownMenuItem key={href} asChild>
      <Link
        href={href}
        aria-current={pathname !== null && isActive(pathname, href) ? "page" : undefined}
      >
        <Icon strokeWidth={1.75} aria-hidden />
        {label}
      </Link>
    </DropdownMenuItem>
  ));
}
