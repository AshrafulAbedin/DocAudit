import { ArrowRight } from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import type { CSSProperties, ReactNode } from "react";

import { WorkflowReel } from "@/components/auth/workflow-reel";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export const metadata: Metadata = {
  title: { absolute: "DocAudit · Audit invoices with evidence" },
};

const stagger = (i: number) => ({ "--i": i }) as CSSProperties;

const STEPS = [
  { title: "Upload", text: "PDFs up to ~1000 pages, phone photos and scans, Excel and CSV registers." },
  { title: "Read", text: "The text layer where there is one, cleaned-up OCR (English and Bangla) where not." },
  { title: "Extract", text: "Every invoice field, with the exact quote it came from. No quote, no value." },
  { title: "Check", text: "Totals, tax, line math and duplicates, recomputed by rules, not guessed." },
];

/** The public front page: what DocAudit is and one way in. No workspace navigation. */
export default function LandingPage() {
  return (
    <>
      <section className="shell stagger grid items-center gap-12 pt-14 pb-20 sm:pt-20 lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)] lg:gap-16 lg:pt-24 lg:pb-28">
        <div className="min-w-0 space-y-8">
          <p className="eyebrow animate-rise" style={stagger(0)}>
            Invoice document intelligence
          </p>
          <h1 className="display animate-rise text-[3rem] sm:text-7xl lg:text-[5.25rem]" style={stagger(1)}>
            Audit invoices <span className="marker">with evidence</span>.
          </h1>
          <p className="animate-rise max-w-xl text-lg leading-relaxed text-muted-foreground" style={stagger(2)}>
            DocAudit reads your invoices, challans and ledgers, quotes the page behind every
            number, checks that the totals add up, and puts only what looks wrong in front of
            you.
          </p>
          <div className="animate-rise flex flex-wrap gap-2.5" style={stagger(3)}>
            <Button asChild size="lg" className="group/cta">
              <Link href="/login">
                Get started
                <ArrowRight className="nudge" strokeWidth={1.75} aria-hidden />
              </Link>
            </Button>
            <Button asChild size="lg" variant="outline">
              <a href="#how">See how it works</a>
            </Button>
          </div>
        </div>
        <div className="animate-rise" style={stagger(4)}>
          <WorkflowReel />
        </div>
      </section>

      <section id="how" aria-labelledby="how-title" className="shell scroll-mt-24 pb-20 sm:pb-28">
        <Heading id="how-title" eyebrow="How it works">
          Four steps, <span className="text-muted-foreground">each one on the record.</span>
        </Heading>
        <ol className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {STEPS.map((step, i) => (
            <li key={step.title} className="surface flex flex-col gap-10 p-7">
              <span className="display text-6xl text-ink-faint/60 tabular-nums" aria-hidden>
                {String(i + 1).padStart(2, "0")}
              </span>
              <div className="space-y-2">
                <h3 className="text-xl font-semibold tracking-[-0.03em]">{step.title}</h3>
                <p className="text-[0.9375rem] leading-relaxed text-muted-foreground">{step.text}</p>
              </div>
            </li>
          ))}
        </ol>
      </section>

      <section id="why" aria-labelledby="why-title" className="shell scroll-mt-24 pb-20 sm:pb-28">
        <Heading id="why-title" eyebrow="Why DocAudit">
          Built for numbers <span className="marker">you have to defend</span>.
        </Heading>
        <div className="grid gap-4 md:grid-cols-6">
          <Card className="md:col-span-4 md:row-span-2" eyebrow="Evidence for every value" title="No quote, no value.">
            <p className="max-w-md leading-relaxed text-muted-foreground">
              Each field is stored with the words it was read from, and the quote is checked
              against the page. If the source doesn&apos;t say it, the field stays empty and a
              person decides.
            </p>
            {/* An illustration of the review screen, not data from any document. */}
            <figure
              aria-label="Illustration: a total highlighted in the page text"
              className="mt-auto rounded-2xl border bg-surface-soft p-5 font-mono text-[0.8125rem] leading-7 text-muted-foreground"
            >
              <p>Subtotal ............ 1,000.00</p>
              <p>VAT 19% ............... 190.00</p>
              <p>
                <span className="rounded-[0.3rem] bg-marker px-1 py-0.5 text-marker-ink">
                  Total due ........... 1,190.00
                </span>
              </p>
            </figure>
          </Card>
          <Card className="md:col-span-2" eyebrow="Rules, not guesses" title="Totals that add up.">
            <p className="leading-relaxed text-muted-foreground">
              Exact decimal maths on lines, tax and totals. A mismatch shows what was expected
              next to what is printed.
            </p>
          </Card>
          <Card className="md:col-span-2" eyebrow="Cross-verification" title="PDF against the ledger.">
            <p className="leading-relaxed text-muted-foreground">
              Match invoices against another PDF or an accounting export, field by field.
            </p>
          </Card>
          <Card className="md:col-span-3" eyebrow="Real-world files" title="Scans, photos, Bangla.">
            <p className="leading-relaxed text-muted-foreground">
              Phone photos and scans are cleaned up before OCR, and Bangla text, digits and
              taka amounts are read.
            </p>
          </Card>
          <Card className="md:col-span-3" eyebrow="Audit trail" title="Every correction kept.">
            <p className="leading-relaxed text-muted-foreground">
              Who changed what, when and why: corrections are versioned and re-validated.
            </p>
          </Card>
        </div>
      </section>

      <section className="shell pb-24">
        <div className="surface flex flex-col items-start gap-6 p-8 sm:flex-row sm:items-center sm:justify-between sm:p-12">
          <div className="space-y-2">
            <h2 className="display text-4xl sm:text-5xl">Start with one file.</h2>
            <p className="text-muted-foreground">Sign in, drop an invoice, see what it says.</p>
          </div>
          <Button asChild size="lg" className="group/cta">
            <Link href="/login">
              Sign in
              <ArrowRight className="nudge" strokeWidth={1.75} aria-hidden />
            </Link>
          </Button>
        </div>
      </section>
    </>
  );
}

function Heading({ id, eyebrow, children }: { id: string; eyebrow: string; children: ReactNode }) {
  return (
    <div className="mb-10 max-w-3xl space-y-4 sm:mb-14">
      <p className="eyebrow">{eyebrow}</p>
      <h2 id={id} className="display text-4xl sm:text-5xl lg:text-6xl">
        {children}
      </h2>
    </div>
  );
}

function Card({
  eyebrow,
  title,
  className,
  children,
}: {
  eyebrow: string;
  title: string;
  className?: string;
  children: ReactNode;
}) {
  return (
    <article className={cn("surface flex flex-col gap-3 p-7 sm:p-8", className)}>
      <p className="eyebrow">{eyebrow}</p>
      <h3 className="text-2xl font-semibold tracking-[-0.03em]">{title}</h3>
      {children}
    </article>
  );
}
