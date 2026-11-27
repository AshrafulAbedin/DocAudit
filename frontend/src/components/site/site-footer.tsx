import Link from "next/link";

import { Logo } from "@/components/site/logo";
import { NAV_ITEMS } from "@/components/site/nav";

/** Solid deep-emerald footer in light mode, neutral black in dark mode. */
export function SiteFooter() {
  return (
    <footer className="mt-auto bg-[#0d4638] text-white/78 dark:border-t dark:border-border dark:bg-[#050505]">
      <div className="mx-auto grid max-w-[82rem] gap-10 px-4 py-14 sm:px-6 md:grid-cols-[1.4fr_1fr]">
        <div className="max-w-md space-y-4">
          <Logo inverted />
          <p className="text-[15px] leading-relaxed">
            Ingests invoices from PDFs, scans and spreadsheets, extracts every field with the
            evidence behind it, validates the numbers, and puts what needs a human in front of
            one.
          </p>
        </div>
        <nav aria-label="Footer">
          <h2 className="mb-4 text-sm font-bold text-white">Workspace</h2>
          <ul className="grid grid-cols-2 gap-x-6 gap-y-2.5 text-[15px]">
            {NAV_ITEMS.map(({ href, label }) => (
              <li key={href}>
                <Link href={href} className="transition-colors duration-150 hover:text-white">
                  {label}
                </Link>
              </li>
            ))}
          </ul>
        </nav>
      </div>
      <div className="border-t border-white/10">
        <p className="mx-auto max-w-[82rem] px-4 py-5 text-sm sm:px-6">
          © DocAudit. Every extracted value links back to its source.
        </p>
      </div>
    </footer>
  );
}
