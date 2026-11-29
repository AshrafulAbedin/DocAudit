"use client";

import {
  CircleAlert,
  CloudUpload,
  Copy,
  FileText,
  LoaderCircle,
  X,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { useCallback, useRef, useState, type DragEvent, type KeyboardEvent } from "react";

import { StatusBadge } from "@/components/documents/status-badge";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { ApiError, uploadFile } from "@/lib/api";
import { formatBytes } from "@/lib/format";
import { fxUploaded } from "@/lib/fx";
import { isActive, useDocument } from "@/lib/queries";
import { cn } from "@/lib/utils";

const ACCEPT = ".pdf,.jpg,.jpeg,.png,.tif,.tiff,.xlsx,.xls,.csv";
const PARALLEL_UPLOADS = 3;

type Item = {
  key: string;
  file: File;
  phase: "waiting" | "uploading" | "accepted" | "rejected";
  progress: number; // 0-1, upload only
  documentId?: string;
  duplicateOf?: string | null;
  message?: string;
};

let counter = 0;

export function UploadCenter() {
  const [items, setItems] = useState<Item[]>([]);
  const [dragging, setDragging] = useState(false);
  const [running, setRunning] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const uploadButton = useRef<HTMLButtonElement>(null);

  const update = useCallback((key: string, change: Partial<Item>) => {
    setItems((current) => current.map((it) => (it.key === key ? { ...it, ...change } : it)));
  }, []);

  function add(files: FileList | File[]) {
    const added = Array.from(files).map(
      (file): Item => ({ key: `${++counter}-${file.name}`, file, phase: "waiting", progress: 0 }),
    );
    setItems((current) => [...current, ...added]);
  }

  /** Uploads one file; true when the server accepted it. */
  async function uploadOne(item: Item): Promise<boolean> {
    update(item.key, { phase: "uploading", progress: 0 });
    try {
      const response = await uploadFile(item.file, (progress) => update(item.key, { progress }));
      const accepted = response.documents[0];
      if (accepted) {
        update(item.key, {
          phase: "accepted",
          progress: 1,
          documentId: accepted.id,
          duplicateOf: accepted.duplicate_of,
        });
        return true;
      }
      update(item.key, { phase: "rejected", message: response.rejected[0]?.message });
    } catch (error) {
      update(item.key, {
        phase: "rejected",
        message: error instanceof ApiError ? error.message : "Upload failed",
      });
    }
    return false;
  }

  async function start() {
    const queue = items.filter((it) => it.phase === "waiting");
    setRunning(true);
    let accepted = 0;
    const workers = Array.from({ length: Math.min(PARALLEL_UPLOADS, queue.length) }, async () => {
      for (let next = queue.shift(); next; next = queue.shift()) {
        if (await uploadOne(next)) accepted++;
      }
    });
    await Promise.all(workers);
    setRunning(false);
    if (accepted > 0) fxUploaded(uploadButton.current);
  }

  function onDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragging(false);
    if (event.dataTransfer.files.length) add(event.dataTransfer.files);
  }

  function onKey(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      input.current?.click();
    }
  }

  const waiting = items.filter((it) => it.phase === "waiting").length;
  const finished = items.filter((it) => it.phase === "accepted" || it.phase === "rejected");

  return (
    <div className="space-y-6">
      <div
        role="button"
        tabIndex={0}
        data-press="soft"
        aria-label="Choose files to upload, or drop them here"
        onClick={() => input.current?.click()}
        onKeyDown={onKey}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        className={cn(
          "group/drop relative flex cursor-pointer flex-col items-start gap-8 overflow-hidden rounded-3xl border border-dashed bg-card p-7 outline-none transition-[scale,background-color,border-color] duration-500 ease-spring sm:flex-row sm:items-end sm:justify-between sm:p-10",
          dragging
            ? "scale-[1.01] border-foreground bg-marker-soft"
            : "border-line-strong hover:border-foreground/50 hover:bg-surface-hover",
        )}
      >
        <div className="max-w-xl space-y-3">
          <p className="eyebrow">{dragging ? "Release to add" : "Drop zone"}</p>
          <p className="display text-3xl sm:text-[2.75rem]">
            {dragging ? "Let go." : "Drop files here, or click to choose."}
          </p>
          <p className="leading-relaxed text-muted-foreground">
            PDF (up to ~1000 pages), JPG, PNG, TIFF, XLSX, XLS and CSV. The type is checked from
            the file&apos;s content, not its name.
          </p>
        </div>
        <span
          aria-hidden
          className={cn(
            "inline-flex size-16 shrink-0 items-center justify-center rounded-full border bg-background transition-[translate,background-color,color] duration-500 ease-spring group-hover/drop:-translate-y-1",
            dragging && "-translate-y-1.5 border-transparent bg-foreground text-background",
          )}
        >
          <CloudUpload className="size-6" strokeWidth={1.5} />
        </span>
        <input
          ref={input}
          type="file"
          multiple
          accept={ACCEPT}
          className="sr-only"
          tabIndex={-1}
          onChange={(e) => {
            if (e.target.files?.length) add(e.target.files);
            e.target.value = ""; // choosing the same file again still fires onChange
          }}
        />
      </div>

      {items.length > 0 && (
        <div className="flex flex-wrap items-center gap-2.5">
          <Button ref={uploadButton} onClick={() => void start()} disabled={running || waiting === 0}>
            {running ? (
              <LoaderCircle className="animate-spin" strokeWidth={1.75} aria-hidden />
            ) : (
              <CloudUpload strokeWidth={1.75} aria-hidden />
            )}
            {waiting > 0 ? `Upload ${waiting} file${waiting === 1 ? "" : "s"}` : "Uploaded"}
          </Button>
          {finished.length > 0 && !running && (
            <Button
              variant="ghost"
              onClick={() =>
                setItems((current) =>
                  current.filter((it) => it.phase === "waiting" || it.phase === "uploading"),
                )
              }
            >
              Clear finished
            </Button>
          )}
        </div>
      )}

      {items.length > 0 && (
        <ul className="surface divide-y overflow-hidden" aria-live="polite">
          {items.map((item) => (
            <UploadRow
              key={item.key}
              item={item}
              onRemove={() => setItems((current) => current.filter((it) => it.key !== item.key))}
            />
          ))}
        </ul>
      )}
    </div>
  );
}

function UploadRow({ item, onRemove }: { item: Item; onRemove: () => void }) {
  return (
    <li className="animate-rise px-5 py-4 sm:px-6">
      <div className="flex items-center gap-4">
        <span className="inline-flex size-10 shrink-0 items-center justify-center rounded-xl bg-surface-soft text-muted-foreground">
          <FileText className="size-[1.1rem]" strokeWidth={1.75} aria-hidden />
        </span>
        <div className="min-w-0 flex-1">
          <p className="truncate font-medium">{item.file.name}</p>
          <p className="font-mono text-xs text-muted-foreground">{formatBytes(item.file.size)}</p>
        </div>
        {item.phase === "waiting" && (
          <Button variant="ghost" size="icon-sm" onClick={onRemove} aria-label={`Remove ${item.file.name}`}>
            <X strokeWidth={1.75} aria-hidden />
          </Button>
        )}
      </div>

      {item.phase === "uploading" && (
        <div className="mt-3 space-y-1.5 ps-14">
          <Progress value={Math.round(item.progress * 100)} aria-label="Upload progress" />
          <p className="font-mono text-xs text-muted-foreground tabular-nums">
            Uploading… {Math.round(item.progress * 100)}%
          </p>
        </div>
      )}
      {item.phase === "rejected" && (
        <Note icon={CircleAlert} tone="danger">
          {item.message ?? "The file was not accepted"}
        </Note>
      )}
      {item.phase === "accepted" && item.documentId && (
        <>
          {item.duplicateOf && (
            <Note icon={Copy} tone="info">
              The same file was uploaded before; it is processed again and flagged.
            </Note>
          )}
          <Processing documentId={item.documentId} />
        </>
      )}
    </li>
  );
}

/** After the upload: the document's own progress through the pipeline. */
function Processing({ documentId }: { documentId: string }) {
  const { data: document, isError } = useDocument(documentId);
  if (isError) return <Note icon={CircleAlert} tone="danger">Status unavailable</Note>;
  if (!document) return null;
  const busy = isActive(document.status);
  return (
    <div className="mt-3 space-y-2.5 ps-14">
      <div className="flex flex-wrap items-center gap-3">
        <StatusBadge status={document.status} />
        {!busy && document.status !== "failed" && (
          <span className="text-sm text-muted-foreground">
            {document.invoice_count} invoice{document.invoice_count === 1 ? "" : "s"}
            {document.needs_review_count > 0 && `, ${document.needs_review_count} to review`}
          </span>
        )}
        {document.status === "failed" && (
          <span className="text-sm text-danger">{document.error_message}</span>
        )}
        <Link
          href={`/documents/${document.id}`}
          className="ms-auto text-sm font-medium underline decoration-line-strong underline-offset-4 hover:decoration-foreground"
        >
          {busy ? "Details" : "Open"}
        </Link>
      </div>
      {busy && <Progress value={document.progress} aria-label="Processing progress" />}
    </div>
  );
}

function Note({
  icon: Icon,
  tone,
  children,
}: {
  icon: LucideIcon;
  tone: "danger" | "info";
  children: React.ReactNode;
}) {
  return (
    <p
      className={cn(
        "mt-3 ms-14 flex items-start gap-2 rounded-2xl px-3.5 py-2.5 text-sm",
        tone === "danger" ? "bg-danger-soft text-danger" : "bg-info-soft text-info",
      )}
    >
      <Icon className="mt-0.5 size-4 shrink-0" strokeWidth={1.75} aria-hidden />
      <span>{children}</span>
    </p>
  );
}
