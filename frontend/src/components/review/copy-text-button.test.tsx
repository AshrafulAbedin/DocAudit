import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CopyTextButton } from "./page-viewer";

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

afterEach(() => vi.unstubAllGlobals());

describe("CopyTextButton", () => {
  it("copies the page text exactly as read, Bangla included", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
    const text = "নং 101733\nTotal Due: 1,150.00 USD";
    render(<CopyTextButton text={text} />);

    fireEvent.click(screen.getByRole("button", { name: "Copy page text" }));

    expect(await screen.findByRole("button", { name: "Copied" })).toBeInTheDocument();
    expect(writeText).toHaveBeenCalledWith(text);
  });

  it("falls back to the copy command where the Clipboard API is missing (plain http)", async () => {
    vi.stubGlobal("navigator", { ...navigator, clipboard: undefined });
    const execCommand = vi.fn().mockReturnValue(true);
    document.execCommand = execCommand;
    render(<CopyTextButton text="page text" />);

    fireEvent.click(screen.getByRole("button", { name: "Copy page text" }));

    expect(await screen.findByRole("button", { name: "Copied" })).toBeInTheDocument();
    expect(execCommand).toHaveBeenCalledWith("copy");
  });
});
