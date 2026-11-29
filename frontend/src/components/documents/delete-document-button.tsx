"use client";

import { Trash2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { ApiError, type DocumentOut } from "@/lib/api";
import { countOf } from "@/lib/format";
import { isActive, useDeleteDocument } from "@/lib/queries";

type DeletableDocument = Pick<
  DocumentOut,
  "id" | "original_filename" | "invoice_count" | "status"
>;

type DeleteDocumentButtonProps = {
  document: DeletableDocument;
  compact?: boolean;
  onDeleted?: () => void;
};

/** Delete trigger + confirmation dialog. Used in the documents table and on the detail view. */
export function DeleteDocumentButton({
  document,
  compact = false,
  onDeleted,
}: DeleteDocumentButtonProps) {
  const [open, setOpen] = useState(false);
  const remove = useDeleteDocument();

  function confirmDelete() {
    remove.mutate(document.id, {
      onSuccess: () => {
        setOpen(false);
        toast.success("Document deleted");
        onDeleted?.();
      },
      onError: (error) => {
        toast.error(error instanceof ApiError ? error.message : "Could not delete document");
      },
    });
  }

  return (
    <AlertDialog
      open={open}
      onOpenChange={(next) => {
        if (!remove.isPending) setOpen(next);
      }}
    >
      <AlertDialogTrigger asChild>
        {compact ? (
          <Button
            variant="ghost"
            size="icon-sm"
            className="text-muted-foreground hover:bg-danger-soft hover:text-danger"
            aria-label={`Delete ${document.original_filename}`}
            title="Delete document"
          >
            <Trash2 strokeWidth={1.75} aria-hidden />
          </Button>
        ) : (
          <Button variant="destructive" size="sm">
            <Trash2 strokeWidth={1.75} aria-hidden />
            Delete
          </Button>
        )}
      </AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Delete document?</AlertDialogTitle>
          <AlertDialogDescription>
            This permanently deletes{" "}
            <strong className="break-all text-foreground">{document.original_filename}</strong>, its
            stored file, pages, and processing history
            {document.invoice_count > 0
              ? `, along with ${countOf(document.invoice_count, "extracted invoice")}`
              : ""}
            . This cannot be undone.
          </AlertDialogDescription>
        </AlertDialogHeader>
        {isActive(document.status) && (
          <p className="rounded-2xl bg-warning-soft px-4 py-3 text-sm text-warning">
            This document is currently being processed. Deleting it will discard any work in
            progress.
          </p>
        )}
        <AlertDialogFooter>
          <AlertDialogCancel disabled={remove.isPending}>Cancel</AlertDialogCancel>
          <Button
            variant="destructive"
            disabled={remove.isPending}
            onClick={confirmDelete}
          >
            {remove.isPending ? "Deleting…" : "Delete"}
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
