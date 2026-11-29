"use client";

import { CloudUpload } from "lucide-react";
import Link from "next/link";
import { use } from "react";
import { browser } from "react-dom";

import { UploadCenter } from "@/components/upload/upload-center";
import { hasRole } from "@/lib/auth";
import { useSession } from "@/lib/queries";

/**
 * The overview's main block: the upload drop zone for anyone allowed to upload. Logged
 * out, a quiet stand-in that leads to the login page; a viewer is told why it's missing.
 * Browser-only (the session is in sessionStorage): render it inside <Suspense>.
 */
export function OverviewUpload() {
  use(browser("The login session is stored in sessionStorage."));
  const session = useSession();

  if (session === null) {
    return (
      <Link
        href="/login?next=%2Foverview"
        data-press="soft"
        className="card-hover group/cta flex flex-col items-start gap-6 rounded-3xl border border-dashed border-line-strong bg-card/40 p-7 sm:flex-row sm:items-center sm:justify-between sm:p-9"
      >
        <span className="space-y-2">
          <span className="eyebrow block">Upload</span>
          <span className="block text-2xl font-semibold tracking-[-0.03em]">
            Log in to drop your first files here.
          </span>
          <span className="block text-[0.9375rem] text-muted-foreground">
            PDF, JPG, PNG, TIFF, XLSX, XLS and CSV.
          </span>
        </span>
        <span className="inline-flex size-14 shrink-0 items-center justify-center rounded-full border bg-background transition-[translate] duration-500 ease-spring group-hover/cta:-translate-y-1">
          <CloudUpload className="size-5" strokeWidth={1.5} aria-hidden />
        </span>
      </Link>
    );
  }

  if (!hasRole(session, "reviewer")) {
    return (
      <div className="surface space-y-2 p-7">
        <p className="eyebrow">Upload</p>
        <p className="text-lg font-medium">Uploading needs the reviewer role.</p>
        <p className="text-sm text-muted-foreground">
          You are logged in as a {session.user.role}. Ask an admin to change it.
        </p>
      </div>
    );
  }

  return <UploadCenter />;
}
