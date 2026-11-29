"use client";

import { ArrowLeftRight, LoaderCircle } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { AnimatedNumber } from "@/components/motion/animated-number";
import { Button } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/field";
import { ApiError, type CrossVerificationOut } from "@/lib/api";
import { hasRole } from "@/lib/auth";
import { formatMoney } from "@/lib/format";
import {
  useCreateCrossVerification,
  useCrossVerification,
  useDocuments,
  useSession,
} from "@/lib/queries";
import { cn } from "@/lib/utils";

type Result = CrossVerificationOut["results"][number];

const OUTCOME = {
  matched: { label: "Matched", className: "bg-success-soft text-success", dot: "bg-success" },
  mismatched: { label: "Different", className: "bg-danger-soft text-danger", dot: "bg-danger" },
  missing_left: { label: "Only on the right", className: "bg-warning-soft text-warning", dot: "bg-warning" },
  missing_right: { label: "Only on the left", className: "bg-warning-soft text-warning", dot: "bg-warning" },
} as const;

const HOW = [
  {
    title: "Pick the invoices",
    text: "On the left, a processed PDF or a batch of scans: the invoices as they were sent.",
  },
  {
    title: "Pick what to check them against",
    text: "On the right, another PDF or a spreadsheet register, such as an accounting export.",
  },
  {
    title: "See every difference",
    text: "Invoices are matched by number and supplier; each amount, date or field that differs is listed, and so is anything found on one side only.",
  },
];

export function CompareCenter() {
  const session = useSession();
  const documents = useDocuments({ status: ["completed", "needs_review"], limit: 200 });
  const [left, setLeft] = useState("");
  const [right, setRight] = useState("");
  const [runId, setRunId] = useState<string | null>(null);
  const create = useCreateCrossVerification();
  const run = useCrossVerification(runId);
  const options = documents.data?.items ?? [];

  function compare() {
    create.mutate(
      { left, right },
      {
        onSuccess: (cv) => setRunId(cv.id),
        onError: (e) => toast.error(e instanceof ApiError ? e.message : "Could not compare"),
      },
    );
  }

  return (
    <div className="space-y-8">
      <div className="surface grid items-end gap-4 p-6 sm:p-8 md:grid-cols-[1fr_auto_1fr_auto]">
        <DocumentSelect label="Left (e.g. the invoice PDFs)" value={left} onChange={setLeft} options={options} />
        <span
          aria-hidden
          className="mb-1 hidden size-9 items-center justify-center rounded-full border text-muted-foreground md:inline-flex"
        >
          <ArrowLeftRight className="size-4" strokeWidth={1.75} />
        </span>
        <DocumentSelect label="Right (e.g. the accounting export)" value={right} onChange={setRight} options={options} />
        <Button
          onClick={compare}
          disabled={!left || !right || left === right || create.isPending || !hasRole(session, "reviewer")}
        >
          {create.isPending && <LoaderCircle className="animate-spin" strokeWidth={1.75} aria-hidden />}
          Compare
        </Button>
      </div>
      {!hasRole(session, "reviewer") && (
        <p className="text-sm text-muted-foreground">Comparing needs the reviewer role.</p>
      )}

      {run.data?.status === "pending" && (
        <p className="surface flex items-center gap-3 px-7 py-6 text-muted-foreground">
          <LoaderCircle className="size-4 animate-spin" strokeWidth={1.75} aria-hidden /> Comparing…
        </p>
      )}
      {run.data?.status === "failed" && (
        <p role="alert" className="rounded-3xl bg-danger-soft px-5 py-4 text-danger">
          The comparison failed. Try again.
        </p>
      )}
      {run.data?.status === "completed" && <Results run={run.data} />}
      {!runId && (
        <ol className="grid gap-4 md:grid-cols-3">
          {HOW.map((step, i) => (
            <li key={step.title} className="surface flex flex-col gap-8 p-7">
              <span className="display text-5xl text-ink-faint/60 tabular-nums" aria-hidden>
                {String(i + 1).padStart(2, "0")}
              </span>
              <div className="space-y-2">
                <h2 className="text-xl font-semibold tracking-[-0.03em]">{step.title}</h2>
                <p className="text-[0.9375rem] leading-relaxed text-muted-foreground">{step.text}</p>
              </div>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

function DocumentSelect({
  label,
  value,
  onChange,
  options,
}: {
  label: string;
  value: string;
  onChange: (id: string) => void;
  options: { id: string; original_filename: string; invoice_count: number }[];
}) {
  return (
    <label className="space-y-2 text-sm">
      <span className="block font-medium">{label}</span>
      <NativeSelect
        value={value}
        onChange={(e) => onChange(e.target.value)}
        wrapperClassName="block"
      >
        <option value="">Choose a processed document…</option>
        {options.map((d) => (
          <option key={d.id} value={d.id}>
            {d.original_filename} ({d.invoice_count} invoice{d.invoice_count === 1 ? "" : "s"})
          </option>
        ))}
      </NativeSelect>
    </label>
  );
}

function Results({ run }: { run: CrossVerificationOut }) {
  const summary = run.summary as Record<string, number | string>;
  return (
    <div className="space-y-5">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {(["matched", "mismatched", "missing_right", "missing_left"] as const).map((key) => (
          <div key={key} className="surface animate-rise p-5 sm:p-6">
            <p className="flex items-center gap-2 text-sm text-muted-foreground">
              <span aria-hidden className={cn("size-1.5 rounded-full", OUTCOME[key].dot)} />
              {OUTCOME[key].label}
            </p>
            <AnimatedNumber
              value={Number(summary[key] ?? 0)}
              className="display mt-4 block text-5xl"
            />
          </div>
        ))}
      </div>
      <p className="font-mono text-xs text-muted-foreground">
        Totals: left {formatMoney(String(summary.left_total ?? "0"))}, right{" "}
        {formatMoney(String(summary.right_total ?? "0"))}
      </p>
      <ul className="surface divide-y overflow-hidden">
        {run.results.map((result) => (
          <ResultRow key={result.position} result={result} />
        ))}
      </ul>
    </div>
  );
}

function ResultRow({ result }: { result: Result }) {
  const style = OUTCOME[result.outcome];
  const side = (invoice: Result["left_invoice"]) =>
    invoice ? (
      <Link
        href={`/invoices/${invoice.id}`}
        className="underline decoration-transparent underline-offset-4 transition-colors hover:decoration-line-strong"
      >
        <span className="font-medium">{invoice.invoice_number ?? "No number"}</span>{" "}
        <span className="text-muted-foreground">
          {formatMoney(invoice.total, invoice.currency)}
        </span>
      </Link>
    ) : (
      <span className="text-muted-foreground">—</span>
    );
  return (
    <li className="px-5 py-4 sm:px-7">
      <div className="grid items-center gap-3 sm:grid-cols-[9.5rem_1fr_1fr]">
        <span className={cn("w-fit rounded-full px-3 py-1 text-xs font-medium", style.className)}>
          {style.label}
        </span>
        <div className="text-sm">{side(result.left_invoice)}</div>
        <div className="text-sm">{side(result.right_invoice)}</div>
      </div>
      {result.diffs.length > 0 && (
        <table className="mt-3 w-full rounded-2xl bg-surface-soft text-sm">
          <tbody>
            {result.diffs.map((diff) => (
              <tr key={String(diff.field)} className="border-t border-border/60 first:border-0">
                <td className="py-2 ps-4 font-medium">{String(diff.field)}</td>
                <td className="py-2 font-mono">{String(diff.left ?? "—")}</td>
                <td className="py-2 font-mono">{String(diff.right ?? "—")}</td>
                <td className="py-2 pe-4 text-right font-mono text-danger">
                  {diff.delta !== undefined ? `Δ ${String(diff.delta)}` : ""}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </li>
  );
}
