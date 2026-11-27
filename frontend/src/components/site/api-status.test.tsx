import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { TooltipProvider } from "@/components/ui/tooltip";
import { ApiError, getHealth } from "@/lib/api";

import { ApiStatus } from "./api-status";

vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  getHealth: vi.fn(),
}));

function renderStatus() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <TooltipProvider>
        <ApiStatus />
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

describe("ApiStatus", () => {
  beforeEach(() => {
    vi.mocked(getHealth).mockReset();
  });

  it("says online when the health check passes", async () => {
    vi.mocked(getHealth).mockResolvedValue({ status: "ok" });

    renderStatus();

    expect(await screen.findByText("API online")).toBeInTheDocument();
  });

  it("says offline when the API can't be reached", async () => {
    vi.mocked(getHealth).mockRejectedValue(new ApiError(502, "HTTP_ERROR", "Bad gateway"));

    renderStatus();

    expect(await screen.findByText("API offline", {}, { timeout: 3000 })).toBeInTheDocument();
  });

  it("shows a checking state first", () => {
    vi.mocked(getHealth).mockReturnValue(new Promise(() => {}));

    renderStatus();

    expect(screen.getByRole("status")).toHaveTextContent("Checking API");
  });
});
