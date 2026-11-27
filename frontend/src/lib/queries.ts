"use client";

/** TanStack Query hooks: the way components read server state (AGENTS.md). */
import { useQuery } from "@tanstack/react-query";

import { getHealth } from "./api";

export const queryKeys = {
  health: ["health"] as const,
};

/** API reachability, re-checked every 30 s (drives the status dot in the utility bar). */
export function useApiHealth() {
  return useQuery({
    queryKey: queryKeys.health,
    queryFn: getHealth,
    refetchInterval: 30_000,
    retry: 1,
  });
}
