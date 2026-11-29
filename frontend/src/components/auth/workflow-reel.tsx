import { Check } from "lucide-react";

import { cn } from "@/lib/utils";

const ROWS: [string, string][] = [
  ["Supplier", "Northwind Ltd"],
  ["Subtotal", "1,000.00"],
  ["VAT 19%", "190.00"],
  ["Total due", "1,190.00"],
];

const STEPS = ["Upload", "Read", "Extract", "Check"];

/**
 * The login page's moving picture of the pipeline: a document lands, is read, its fields
 * are marked, the totals are checked. Pure CSS on one clock (the reel- rules in globals.css),
 * so it loops without JavaScript; a still frame with reduced motion.
 * An illustration only: the values are not from any document.
 */
export function WorkflowReel({ className }: { className?: string }) {
  return (
    <figure className={cn("surface p-5 sm:p-6", className)}>
      <div className="reel-stage" aria-hidden>
        <div className="reel-doc">
          <div className="reel-doc-head">
            <span className="reel-doc-title">INVOICE</span>
            <span className="reel-bars">
              <span style={{ width: "3.5rem" }} />
              <span style={{ width: "2.25rem" }} />
            </span>
          </div>
          <div className="reel-rows">
            {ROWS.map(([label, value]) => (
              <div key={label} className="reel-row">
                <span>{label}</span>
                <span>{value}</span>
              </div>
            ))}
          </div>
          <span className="reel-scan" />
        </div>
        <span className="reel-check">
          <Check strokeWidth={3} />
          Totals add up
        </span>
      </div>
      <ol className="reel-steps">
        {STEPS.map((step, i) => (
          <li key={step} className="reel-step">
            <i aria-hidden>{String(i + 1).padStart(2, "0")}</i>
            {step}
          </li>
        ))}
      </ol>
      <figcaption className="sr-only">
        How DocAudit works: upload a document, it is read, the invoice fields are extracted
        with their evidence, and the totals are checked.
      </figcaption>
    </figure>
  );
}
