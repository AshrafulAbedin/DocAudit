import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { DocumentStatus } from "@/lib/api";

import { STATUS_STYLE, StatusBadge } from "./status-badge";

const ALL: DocumentStatus[] = [
  "queued",
  "ingesting",
  "ocr",
  "extracting",
  "validating",
  "completed",
  "needs_review",
  "failed",
];

describe("StatusBadge", () => {
  it("has a label and tone for every API status", () => {
    expect(Object.keys(STATUS_STYLE).sort()).toEqual([...ALL].sort());
  });

  it.each([
    ["completed", "Completed", "success"],
    ["needs_review", "Needs review", "warning"],
    ["failed", "Failed", "danger"],
    ["ocr", "Running OCR", "info"],
  ] as const)("shows %s as %s (%s)", (status, label, tone) => {
    render(<StatusBadge status={status} />);

    const badge = screen.getByText(label);
    expect(badge).toHaveAttribute("data-tone", tone);
  });

  it("pulses only while a document is still being processed", () => {
    const { container, rerender } = render(<StatusBadge status="ingesting" />);
    expect(container.querySelector(".animate-pulse-ring")).not.toBeNull();

    rerender(<StatusBadge status="completed" />);
    expect(container.querySelector(".animate-pulse-ring")).toBeNull();
  });
});
