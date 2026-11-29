"use client";

/** TanStack Query hooks: the way components read server state (AGENTS.md). */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSyncExternalStore } from "react";

import {
  correctInvoice,
  createCrossVerification,
  deleteDocument,
  getCorrections,
  getCrossVerification,
  getDocument,
  getDocumentEvents,
  getDocumentResults,
  getHealth,
  getInvoice,
  getPage,
  getPageImage,
  getStats,
  listDocuments,
  listInvoices,
  getAuthConfig,
  firebaseLogin,
  login,
  reprocessDocument,
  resolveIssue,
  search,
  type DocumentFilters,
  type DocumentOut,
  type DocumentStatus,
  type InvoiceChanges,
  type InvoiceFilters,
  type InvoiceOut,
  type SearchMode,
} from "./api";
import { getSession, subscribe, type Session } from "./auth";

export const queryKeys = {
  health: ["health"] as const,
  documents: (filters: DocumentFilters) => ["documents", filters] as const,
  document: (id: string) => ["document", id] as const,
  events: (id: string) => ["document", id, "events"] as const,
  results: (id: string) => ["document", id, "results"] as const,
};

/** Statuses that will still change: keep polling while a document is in one. */
export const ACTIVE_STATUSES: ReadonlySet<DocumentStatus> = new Set([
  "queued",
  "ingesting",
  "ocr",
  "extracting",
  "validating",
]);

export function isActive(status: DocumentStatus): boolean {
  return ACTIVE_STATUSES.has(status);
}

/** API reachability, re-checked every 30 s (drives the status dot in the utility bar). */
export function useApiHealth() {
  return useQuery({
    queryKey: queryKeys.health,
    queryFn: getHealth,
    refetchInterval: 30_000,
    retry: 1,
  });
}

/** The login session (null when logged out); re-renders on login, logout or expiry. */
export function useSession(): Session | null {
  return useSyncExternalStore(subscribe, getSession, () => null);
}

export function useLogin() {
  return useMutation({
    mutationFn: ({ email, password }: { email: string; password: string }) =>
      login(email, password),
  });
}

/** Firebase ID token -> DocAudit session. */
export function useFirebaseLogin() {
  return useMutation({ mutationFn: (idToken: string) => firebaseLogin(idToken) });
}

/** Sign-in options; they only change with a server restart. */
export function useAuthConfig() {
  return useQuery({ queryKey: ["auth-config"], queryFn: getAuthConfig, staleTime: Infinity, retry: 1 });
}

/** The document list; every 3 s while something in it is still processing, else 30 s. */
export function useDocuments(filters: DocumentFilters) {
  return useQuery({
    queryKey: queryKeys.documents(filters),
    queryFn: () => listDocuments(filters),
    placeholderData: (previous) => previous, // keep the table while a new page loads
    refetchInterval: (query) =>
      query.state.data?.items.some((d) => isActive(d.status)) ? 3_000 : 30_000,
  });
}

/** One document; every 2 s until it has finished processing. */
export function useDocument(id: string | null) {
  return useQuery({
    queryKey: queryKeys.document(id ?? ""),
    queryFn: () => getDocument(id as string),
    enabled: id !== null,
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status === undefined || isActive(status) ? 2_000 : false;
    },
  });
}

export function useDocumentEvents(id: string, document: DocumentOut | undefined) {
  return useQuery({
    queryKey: queryKeys.events(id),
    queryFn: () => getDocumentEvents(id),
    enabled: document !== undefined,
    refetchInterval: document && isActive(document.status) ? 2_000 : false,
  });
}

export function useDocumentResults(id: string, document: DocumentOut | undefined) {
  return useQuery({
    queryKey: queryKeys.results(id),
    queryFn: () => getDocumentResults(id),
    // Results exist once processing is over; ask again when the status gets there.
    enabled: document !== undefined && !isActive(document.status),
  });
}

export function useReprocess() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ id, force }: { id: string; force?: boolean }) =>
      reprocessDocument(id, { force }),
    onSuccess: (document) => {
      queryClient.setQueryData(queryKeys.document(document.id), document);
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
      void queryClient.invalidateQueries({ queryKey: ["document", document.id] });
    },
  });
}

export function useDeleteDocument() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => deleteDocument(id),
    onSuccess: (_data, id) => {
      queryClient.removeQueries({ queryKey: ["document", id] });
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
      void queryClient.invalidateQueries({ queryKey: ["invoices"] });
      void queryClient.invalidateQueries({ queryKey: reviewKeys.stats });
      void queryClient.invalidateQueries({ queryKey: ["search"] });
    },
  });
}

// --- review -----------------------------------------------------------------------------------

export const reviewKeys = {
  invoices: (filters: InvoiceFilters) => ["invoices", filters] as const,
  invoice: (id: string) => ["invoice", id] as const,
  corrections: (id: string) => ["invoice", id, "corrections"] as const,
  page: (documentId: string, pageNo: number) => ["page", documentId, pageNo] as const,
  pageImage: (documentId: string, pageNo: number) => ["page-image", documentId, pageNo] as const,
  search: (q: string, mode: SearchMode) => ["search", q, mode] as const,
  crossVerification: (id: string) => ["cross-verification", id] as const,
  stats: ["stats"] as const,
};

export function useInvoices(filters: InvoiceFilters) {
  return useQuery({
    queryKey: reviewKeys.invoices(filters),
    queryFn: () => listInvoices(filters),
    placeholderData: (previous) => previous,
    refetchInterval: 30_000,
  });
}

export function useInvoice(id: string) {
  return useQuery({ queryKey: reviewKeys.invoice(id), queryFn: () => getInvoice(id) });
}

export function useCorrections(id: string) {
  return useQuery({ queryKey: reviewKeys.corrections(id), queryFn: () => getCorrections(id) });
}

export function usePage(documentId: string, pageNo: number | null) {
  return useQuery({
    queryKey: reviewKeys.page(documentId, pageNo ?? 0),
    queryFn: () => getPage(documentId, pageNo as number),
    enabled: pageNo !== null,
    staleTime: Infinity, // page text never changes after processing
  });
}

export function usePageImage(documentId: string, pageNo: number | null, enabled: boolean) {
  return useQuery({
    queryKey: reviewKeys.pageImage(documentId, pageNo ?? 0),
    queryFn: () => getPageImage(documentId, pageNo as number),
    enabled: enabled && pageNo !== null,
    staleTime: Infinity,
    gcTime: 60_000, // images are large: don't keep many around
    retry: false,
  });
}

/** After a change: the invoice, its history, lists and its document all refresh. */
function useAfterInvoiceChange() {
  const queryClient = useQueryClient();
  return (invoice: InvoiceOut) => {
    queryClient.setQueryData(reviewKeys.invoice(invoice.id), invoice);
    void queryClient.invalidateQueries({ queryKey: reviewKeys.corrections(invoice.id) });
    void queryClient.invalidateQueries({ queryKey: ["invoices"] });
    void queryClient.invalidateQueries({ queryKey: ["documents"] });
    void queryClient.invalidateQueries({ queryKey: ["document", invoice.document_id] });
    void queryClient.invalidateQueries({ queryKey: reviewKeys.stats });
  };
}

export function useCorrectInvoice() {
  const refresh = useAfterInvoiceChange();
  return useMutation({
    mutationFn: ({
      id,
      version,
      changes,
      reason,
      status,
    }: {
      id: string;
      version: number;
      changes: InvoiceChanges;
      reason?: string | null;
      status?: "reviewed" | "rejected" | null;
    }) => correctInvoice(id, version, { changes, reason, status }),
    onSuccess: refresh,
  });
}

export function useResolveIssue(invoiceId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ issueId, note }: { issueId: string; note?: string }) =>
      resolveIssue(issueId, note),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: reviewKeys.invoice(invoiceId) });
      void queryClient.invalidateQueries({ queryKey: ["invoices"] });
      void queryClient.invalidateQueries({ queryKey: ["documents"] });
      void queryClient.invalidateQueries({ queryKey: reviewKeys.stats });
    },
  });
}

export function useSearch(q: string, mode: SearchMode) {
  return useQuery({
    queryKey: reviewKeys.search(q, mode),
    queryFn: () => search(q, mode),
    enabled: q.trim().length >= 2,
    placeholderData: (previous) => previous,
    staleTime: 30_000,
  });
}

export function useCreateCrossVerification() {
  return useMutation({
    mutationFn: ({ left, right }: { left: string; right: string }) =>
      createCrossVerification(left, right),
  });
}

/** Polls until the comparison has run. */
export function useCrossVerification(id: string | null) {
  return useQuery({
    queryKey: reviewKeys.crossVerification(id ?? ""),
    queryFn: () => getCrossVerification(id as string),
    enabled: id !== null,
    refetchInterval: (query) => (query.state.data?.status === "pending" ? 1_500 : false),
  });
}

export function useStats() {
  return useQuery({ queryKey: reviewKeys.stats, queryFn: getStats, refetchInterval: 30_000 });
}
