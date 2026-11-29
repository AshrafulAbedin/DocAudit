"use client";

import { Menu } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Suspense } from "react";

import { UserMenu } from "@/components/auth/user-menu";
import { useSlidingIndicator } from "@/components/motion/use-sliding-indicator";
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

/** Sticky, quiet header: wordmark, the section pills (the active pill slides between
 *  sections), and the few global actions.
 *
 *  The current page's highlight needs the URL, which dynamic routes (/documents/[id]) only
 *  know at request time: the links render inside <Suspense>, and the fallback is the same
 *  links without a highlight, so nothing moves when it streams in. */
export function SiteHeader() {
  return (
    <header className="glass sticky top-0 z-40 border-b">
      <div className="shell flex h-[4.5rem] items-center gap-4">
        <Logo href="/overview" />

        <div className="hidden flex-1 justify-center lg:flex">
          <Suspense fallback={<DesktopNav pathname={null} />}>
            <CurrentDesktopNav />
          </Suspense>
        </div>

        <div className="ms-auto flex items-center gap-1.5 lg:ms-0">
          <ThemeToggle />
          <Suspense fallback={null}>
            <UserMenu />
          </Suspense>

          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="outline" size="icon-sm" className="lg:hidden" aria-label="Open menu">
                <Menu strokeWidth={1.75} aria-hidden />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" sideOffset={10} className="min-w-56">
              <Suspense fallback={<MobileNavItems pathname={null} />}>
                <CurrentMobileNavItems />
              </Suspense>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>
    </header>
  );
}

function CurrentDesktopNav() {
  return <DesktopNav pathname={usePathname()} />;
}

function CurrentMobileNavItems() {
  return <MobileNavItems pathname={usePathname()} />;
}

function DesktopNav({ pathname }: { pathname: string | null }) {
  const activeHref =
    pathname === null ? null : (NAV_ITEMS.find((item) => isActive(pathname, item.href))?.href ?? null);
  const { container, indicator } = useSlidingIndicator<HTMLElement>(activeHref);

  return (
    <nav
      ref={container}
      aria-label="Main"
      className="glass relative flex items-center gap-0.5 rounded-full border p-1 [&:not([data-ready])>[data-active=true]]:bg-primary"
    >
      <span
        ref={indicator}
        aria-hidden
        className="pointer-events-none absolute left-0 rounded-full bg-primary opacity-0"
      />
      {NAV_ITEMS.map(({ href, label }) => {
        const active = href === activeHref;
        return (
          <Link
            key={href}
            href={href}
            data-active={active}
            data-press=""
            aria-current={active ? "page" : undefined}
            className={cn(
              "relative z-10 inline-flex h-8 items-center rounded-full px-3.5 text-sm font-medium transition-colors duration-200",
              active ? "text-primary-foreground" : "text-muted-foreground hover:text-foreground",
            )}
          >
            {label}
          </Link>
        );
      })}
    </nav>
  );
}

function MobileNavItems({ pathname }: { pathname: string | null }) {
  return NAV_ITEMS.map(({ href, label, icon: Icon }) => {
    const active = pathname !== null && isActive(pathname, href);
    return (
      <DropdownMenuItem key={href} asChild>
        <Link
          href={href}
          aria-current={active ? "page" : undefined}
          className={cn("text-[0.9375rem]", active && "bg-accent font-medium")}
        >
          <Icon strokeWidth={1.75} aria-hidden />
          {label}
        </Link>
      </DropdownMenuItem>
    );
  });
}
