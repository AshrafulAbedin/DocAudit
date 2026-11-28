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

  const update = useCallback((key: string, change: Partial<Item>) => {
    setItems((current) => current.map((it) => (it.key === key ? { ...it, ...change } : it)));
  }, []);

  function add(files: FileList | File[]) {
    const added = Array.from(files).map(
      (file): Item => ({ key: `${++counter}-${file.name}`, file, phase: "waiting", progress: 0 }),
    );
    setItems((current) => [...current, ...added]);
  }

  async function uploadOne(item: Item) {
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
      } else {
        update(item.key, { phase: "rejected", message: response.rejected[0]?.message });
      }
    } catch (error) {
      update(item.key, {
        phase: "rejected",
        message: error instanceof ApiError ? error.message : "Upload failed",
      });
    }
  }

  async function start() {
    const queue = items.filter((it) => it.phase === "waiting");
    setRunning(true);
    const workers = Array.from({ length: Math.min(PARALLEL_UPLOADS, queue.length) }, async () => {
      for (let next = queue.shift(); next; next = queue.shift()) await uploadOne(next);
    });
    await Promise.all(workers);
    setRunning(false);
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
          "flex cursor-pointer flex-col items-center gap-3 rounded-2xl border-2 border-dashed bg-card px-6 py-14 text-center transition-colors duration-200 outline-none focus-visible:ring-3 focus-visible:ring-brand/30",
          dragging ? "border-brand bg-brand-soft" : "hover:border-brand/60 hover:bg-surface-hover",
        )}
      >
        <span className="icon-chip">
          <CloudUpload className="size-5" strokeWidth={1.75} aria-hidden />
        </span>
        <p className="text-lg font-semibold text-heading">Drop files here, or click to choose</p>
        <p className="max-w-lg text-sm text-muted-foreground">
          PDF (up to ~1000 pages), JPG, PNG, TIFF, XLSX, XLS and CSV. The type is checked from
          the file&apos;s content, not its name.
        </p>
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
        <div className="flex flex-wrap items-center gap-3">
          <Button
            onClick={() => void start()}
            disabled={running || waiting === 0}
            className="h-10 rounded-[10px] px-5 font-semibold"
          >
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
              className="h-10 rounded-[10px]"
              onClick={() =>
                setItems((current) =>
                  current.filter((it) => it.phase === "waiting" || it.phase === "uploading"),
                )
              }
            >
              Clear finished
            </Button>
          )}
          <Button asChild variant="outline" className="ms-auto h-10 rounded-[10px]">
            <Link href="/documents">All documents</Link>
          </Button>
        </div>
      )}

      <ul className="space-y-3" aria-live="polite">
        {items.map((item) => (
          <UploadRow
            key={item.key}
            item={item}
            onRemove={() => setItems((current) => current.filter((it) => it.key !== item.key))}
          />
        ))}
      </ul>
    </div>
  );
}

function UploadRow({ item, onRemove }: { item: Item; onRemove: () => void }) {
  return (
    <li className="rounded-2xl border bg-card p-4 shadow-xs">
      <div className="flex items-center gap-3">
        <FileText className="size-5 shrink-0 text-muted-foreground" strokeWidth={1.75} aria-hidden />
        <div className="min-w-0 flex-1">
          <p className="truncate font-semibold">{item.file.name}</p>
          <p className="text-xs text-muted-foreground">{formatBytes(item.file.size)}</p>
        </div>
        {item.phase === "waiting" && (
          <Button variant="ghost" size="icon" onClick={onRemove} aria-label={`Remove ${item.file.name}`}>
            <X strokeWidth={1.75} aria-hidden />
          </Button>
        )}
      </div>

      {item.phase === "uploading" && (
        <div className="mt-3 space-y-1">
          <Progress value={Math.round(item.progress * 100)} aria-label="Upload progress" />
          <p className="text-xs text-muted-foreground">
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
    <div className="mt-3 space-y-2">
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
          className="ms-auto text-sm font-semibold text-brand-text underline-offset-4 hover:underline"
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
        "mt-3 flex items-start gap-2 rounded-[10px] px-3 py-2 text-sm",
        tone === "danger" ? "bg-danger-soft text-danger" : "bg-info-soft text-info",
      )}
    >
      <Icon className="mt-0.5 size-4 shrink-0" strokeWidth={1.75} aria-hidden />
      <span>{children}</span>
    </p>
  );
}
