"use client";

import { ChevronLeft, ChevronRight, FileImage, FileText } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { usePage, usePageImage } from "@/lib/queries";
import { cn } from "@/lib/utils";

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
    <div className="flex h-full flex-col overflow-hidden rounded-2xl border bg-card shadow-xs">
      <div className="flex items-center gap-2 border-b px-3 py-2">
        <Button
          variant="ghost"
          size="icon"
          aria-label="Previous page"
          disabled={index <= 0}
          onClick={() => onPage(pages[index - 1])}
        >
          <ChevronLeft strokeWidth={1.75} aria-hidden />
        </Button>
        <span className="text-sm font-semibold tabular-nums">
          Page {page}
          {text.data?.sheet_name && ` · ${text.data.sheet_name}`}
        </span>
        <Button
          variant="ghost"
          size="icon"
          aria-label="Next page"
          disabled={index < 0 || index >= pages.length - 1}
          onClick={() => onPage(pages[index + 1])}
        >
          <ChevronRight strokeWidth={1.75} aria-hidden />
        </Button>
        {text.data?.method === "ocr" && text.data.ocr_confidence && (
          <span className="text-xs text-muted-foreground">OCR {text.data.ocr_confidence}%</span>
        )}
        {hasImage && (
          <div role="group" aria-label="View" className="ms-auto flex rounded-[10px] border p-0.5">
            {(["image", "text"] as const).map((mode) => (
              <button
                key={mode}
                type="button"
                aria-pressed={shown === mode}
                onClick={() => setView(mode)}
                className={cn(
                  "inline-flex h-7 items-center gap-1.5 rounded-lg px-2.5 text-xs font-semibold",
                  shown === mode ? "bg-brand text-on-brand" : "text-muted-foreground",
                )}
              >
                {mode === "image" ? (
                  <FileImage className="size-3.5" strokeWidth={1.75} aria-hidden />
                ) : (
                  <FileText className="size-3.5" strokeWidth={1.75} aria-hidden />
                )}
                {mode === "image" ? "Image" : "Text"}
              </button>
            ))}
          </div>
        )}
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

function PageImage({ documentId, page }: { documentId: string; page: number }) {
  const image = usePageImage(documentId, page, true);
  const url = useMemo(() => (image.data ? URL.createObjectURL(image.data) : null), [image.data]);
  useEffect(() => () => {
    if (url) URL.revokeObjectURL(url); // free the image when it's replaced or unmounted
  }, [url]);

  if (image.isError) return <p className="p-4 text-sm text-danger">No preview for this page.</p>;
  if (!url) return <div className="m-4 aspect-[3/4] animate-pulse rounded-lg bg-muted" />;
  return (
    // eslint-disable-next-line @next/next/no-img-element -- a blob: URL, not an optimizable asset
    <img src={url} alt={`Page ${page}`} className="mx-auto block max-w-full bg-white" />
  );
}

function PageText({ text, highlight }: { text: string | undefined; highlight: Highlight | null }) {
  const mark = useRef<HTMLElement>(null);
  useEffect(() => {
    mark.current?.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [highlight]);

  if (text === undefined) return <div className="m-4 h-64 animate-pulse rounded-lg bg-muted" />;
  if (!text.trim()) return <p className="p-4 text-sm text-muted-foreground">No text on this page.</p>;

  const start = highlight?.start ?? null;
  const end = highlight?.end ?? null;
  const valid = start !== null && end !== null && start >= 0 && end <= text.length && start < end;
  return (
    <pre className="p-4 font-mono text-[13px] leading-relaxed whitespace-pre-wrap text-foreground">
      {valid ? (
        <>
          {text.slice(0, start)}
          <mark ref={mark} className="rounded bg-gold-soft px-0.5 text-foreground ring-2 ring-gold">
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
