"use client";

import { Check, ChevronLeft, ChevronRight, Copy, FileImage, FileText } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Segmented } from "@/components/ui/segmented";
import { Skeleton } from "@/components/ui/skeleton";
import { usePage, usePageImage } from "@/lib/queries";

export type Highlight = { page: number; start: number | null; end: number | null; quote: string };

/**
 * One page of the source document: the image (PDF page or scan) or the text that was read
 * from it. With a `highlight`, the text view marks the evidence (exact character offsets
 * found by the evidence check) and scrolls to it.
 */
export function PageViewer({
  documentId,
  pages,
  page,
  onPage,
  highlight,
}: {
  documentId: string;
  pages: number[];
  page: number;
  onPage: (page: number) => void;
  highlight: Highlight | null;
}) {
  const text = usePage(documentId, page);
  const hasImage = text.data?.has_image ?? false;
  const [view, setView] = useState<"image" | "text">("image");
  const shown = hasImage && view === "image" && !(highlight && highlight.page === page)
    ? "image"
    : "text";
  const index = pages.indexOf(page);

  return (
    <div className="surface flex h-full flex-col overflow-hidden">
      <div className="flex flex-wrap items-center gap-1.5 border-b px-3 py-2.5">
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label="Previous page"
          disabled={index <= 0}
          onClick={() => onPage(pages[index - 1])}
        >
          <ChevronLeft strokeWidth={1.75} aria-hidden />
        </Button>
        <span className="px-1 font-mono text-xs tabular-nums">
          Page {page}
          {text.data?.sheet_name && ` · ${text.data.sheet_name}`}
        </span>
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label="Next page"
          disabled={index < 0 || index >= pages.length - 1}
          onClick={() => onPage(pages[index + 1])}
        >
          <ChevronRight strokeWidth={1.75} aria-hidden />
        </Button>
        {text.data?.method === "ocr" && text.data.ocr_confidence && (
          <span className="rounded-full bg-muted px-2 py-0.5 font-mono text-[0.625rem] text-muted-foreground">
            OCR {text.data.ocr_confidence}%
          </span>
        )}
        <div className="ms-auto flex items-center gap-2">
          {shown === "text" && text.data?.text.trim() && <CopyTextButton text={text.data.text} />}
          {hasImage && (
            <Segmented
              kind="toggle"
              size="sm"
              label="View"
              value={shown}
              onChange={setView}
              options={[
                {
                  value: "image",
                  label: (
                    <>
                      <FileImage className="size-3.5" strokeWidth={1.75} aria-hidden />
                      Image
                    </>
                  ),
                },
                {
                  value: "text",
                  label: (
                    <>
                      <FileText className="size-3.5" strokeWidth={1.75} aria-hidden />
                      Text
                    </>
                  ),
                },
              ]}
            />
          )}
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-auto bg-surface-soft">
        {shown === "image" ? (
          <PageImage documentId={documentId} page={page} />
        ) : text.isError ? (
          <p className="p-4 text-sm text-danger">The page text could not be loaded.</p>
        ) : (
          <PageText text={text.data?.text} highlight={highlight?.page === page ? highlight : null} />
        )}
      </div>
    </div>
  );
}

/** Copies the page text as read (OCR or text layer), e.g. to paste it into a translator. */
export function CopyTextButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(timer);
  }, [copied]);

  async function copy() {
    try {
      await copyToClipboard(text);
      setCopied(true);
      toast.success("Page text copied");
    } catch {
      toast.error("Could not copy: select the text and copy it by hand");
    }
  }

  return (
    <button
      type="button"
      onClick={copy}
      aria-label={copied ? "Copied" : "Copy page text"}
      title="Copy page text"
      data-press=""
      className="inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-xs font-medium text-muted-foreground transition-colors hover:border-line-strong hover:text-foreground"
    >
      {copied ? (
        <Check className="size-3.5 animate-pop text-success" strokeWidth={2} aria-hidden />
      ) : (
        <Copy className="size-3.5" strokeWidth={1.75} aria-hidden />
      )}
      {copied ? "Copied" : "Copy"}
    </button>
  );
}

/** The Clipboard API needs a secure context (https or localhost). Opened over plain http on
 *  the LAN it is missing, so fall back to the older copy command. */
async function copyToClipboard(text: string): Promise<void> {
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(text);
    return;
  }
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.opacity = "0";
  document.body.appendChild(area);
  area.select();
  const ok = document.execCommand("copy");
  area.remove();
  if (!ok) throw new Error("copy command refused");
}

function PageImage({ documentId, page }: { documentId: string; page: number }) {
  const image = usePageImage(documentId, page, true);
  const url = useMemo(() => (image.data ? URL.createObjectURL(image.data) : null), [image.data]);
  useEffect(() => () => {
    if (url) URL.revokeObjectURL(url); // free the image when it's replaced or unmounted
  }, [url]);

  if (image.isError) return <p className="p-6 text-sm text-danger">No preview for this page.</p>;
  if (!url) return <Skeleton className="m-5 aspect-[3/4] rounded-2xl" />;
  return (
    // eslint-disable-next-line @next/next/no-img-element -- a blob: URL, not an optimizable asset
    <img
      src={url}
      alt={`Page ${page}`}
      className="mx-auto my-5 block max-w-[calc(100%-2.5rem)] animate-rise rounded-lg bg-white ring-1 ring-border"
    />
  );
}

function PageText({ text, highlight }: { text: string | undefined; highlight: Highlight | null }) {
  const mark = useRef<HTMLElement>(null);
  useEffect(() => {
    mark.current?.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [highlight]);

  if (text === undefined) return <Skeleton className="m-5 h-64 rounded-2xl" />;
  if (!text.trim()) return <p className="p-6 text-sm text-muted-foreground">No text on this page.</p>;

  const start = highlight?.start ?? null;
  const end = highlight?.end ?? null;
  const valid = start !== null && end !== null && start >= 0 && end <= text.length && start < end;
  return (
    <pre className="p-6 font-mono text-[0.8125rem] leading-relaxed whitespace-pre-wrap text-foreground">
      {valid ? (
        <>
          {text.slice(0, start)}
          <mark ref={mark} className="animate-pop rounded-[0.3rem] bg-marker px-0.5 text-marker-ink">
            {text.slice(start, end)}
          </mark>
          {text.slice(end)}
        </>
      ) : (
        text
      )}
    </pre>
  );
}
