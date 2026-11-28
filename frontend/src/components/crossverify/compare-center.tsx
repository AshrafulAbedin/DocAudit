"use client";

import { ArrowLeftRight, LoaderCircle } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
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
  matched: { label: "Matched", className: "bg-success-soft text-success" },
  mismatched: { label: "Different", className: "bg-danger-soft text-danger" },
  missing_left: { label: "Only on the right", className: "bg-warning-soft text-warning" },
  missing_right: { label: "Only on the left", className: "bg-warning-soft text-warning" },
} as const;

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
    <div className="space-y-6">
      <div className="grid items-end gap-3 rounded-2xl border bg-card p-5 shadow-xs md:grid-cols-[1fr_auto_1fr_auto]">
        <DocumentSelect label="Left (e.g. the invoice PDFs)" value={left} onChange={setLeft} options={options} />
        <ArrowLeftRight className="mb-2.5 hidden size-5 text-muted-foreground md:block" strokeWidth={1.75} aria-hidden />
        <DocumentSelect label="Right (e.g. the accounting export)" value={right} onChange={setRight} options={options} />
        <Button
          onClick={compare}
          disabled={!left || !right || left === right || create.isPending || !hasRole(session, "reviewer")}
          className="h-10 rounded-[10px] px-5 font-semibold"
        >
          {create.isPending && <LoaderCircle className="animate-spin" strokeWidth={1.75} aria-hidden />}
          Compare
        </Button>
      </div>
      {!hasRole(session, "reviewer") && (
        <p className="text-sm text-muted-foreground">Comparing needs the reviewer role.</p>
      )}

      {run.data?.status === "pending" && (
        <p className="flex items-center gap-2 text-muted-foreground">
          <LoaderCircle className="size-4 animate-spin" strokeWidth={1.75} aria-hidden /> Comparing…
        </p>
      )}
      {run.data?.status === "failed" && (
        <p role="alert" className="rounded-xl bg-danger-soft px-4 py-3 text-danger">
          The comparison failed. Try again.
        </p>
      )}
      {run.data?.status === "completed" && <Results run={run.data} />}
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
    <label className="space-y-1 text-sm">
      <span className="font-semibold">{label}</span>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="h-10 w-full rounded-[10px] border bg-background px-3"
      >
        <option value="">Choose a processed document…</option>
        {options.map((d) => (
          <option key={d.id} value={d.id}>
            {d.original_filename} ({d.invoice_count} invoice{d.invoice_count === 1 ? "" : "s"})
          </option>
        ))}
      </select>
    </label>
  );
}

function Results({ run }: { run: CrossVerificationOut }) {
  const summary = run.summary as Record<string, number | string>;
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-4">
        {(["matched", "mismatched", "missing_right", "missing_left"] as const).map((key) => (
          <div key={key} className={cn("rounded-2xl p-4", OUTCOME[key].className)}>
            <p className="text-2xl font-extrabold tabular-nums">{summary[key] ?? 0}</p>
            <p className="text-sm font-semibold">{OUTCOME[key].label}</p>
          </div>
        ))}
      </div>
      <p className="text-sm text-muted-foreground">
        Totals: left {formatMoney(String(summary.left_total ?? "0"))}, right{" "}
        {formatMoney(String(summary.right_total ?? "0"))}
      </p>
      <ul className="space-y-2">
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
      <Link href={`/invoices/${invoice.id}`} className="hover:underline">
        <span className="font-semibold">{invoice.invoice_number ?? "No number"}</span>{" "}
        <span className="text-muted-foreground">
          {formatMoney(invoice.total, invoice.currency)}
        </span>
      </Link>
    ) : (
      <span className="text-muted-foreground">—</span>
    );
  return (
    <li className="rounded-2xl border bg-card p-4 shadow-xs">
      <div className="grid items-center gap-3 sm:grid-cols-[8rem_1fr_1fr]">
        <span className={cn("w-fit rounded-full px-2.5 py-0.5 text-xs font-semibold", style.className)}>
          {style.label}
        </span>
        <div className="text-sm">{side(result.left_invoice)}</div>
        <div className="text-sm">{side(result.right_invoice)}</div>
      </div>
      {result.diffs.length > 0 && (
        <table className="mt-3 w-full text-sm">
          <tbody>
            {result.diffs.map((diff) => (
              <tr key={String(diff.field)} className="border-t">
                <td className="py-1.5 font-semibold">{String(diff.field)}</td>
                <td className="py-1.5 font-mono">{String(diff.left ?? "—")}</td>
                <td className="py-1.5 font-mono">{String(diff.right ?? "—")}</td>
                <td className="py-1.5 text-right font-mono text-danger">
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
