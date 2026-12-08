export interface SingleFlightRunner {
  isRunning(): boolean;
  run<T>(fn: () => Promise<T>): Promise<{ executed: boolean; value?: T }>;
}

/**
 * Synchronous in-flight mutex preventing rapid double-clicks or keyboard re-triggers
 * from dispatching overlapping backend mutations within the same render frame.
 */
export function createSingleFlightRunner(): SingleFlightRunner {
  let active = false;
  return {
    isRunning(): boolean {
      return active;
    },
    async run<T>(fn: () => Promise<T>): Promise<{ executed: boolean; value?: T }> {
      if (active) {
        return { executed: false };
      }
      active = true;
      try {
        const value = await fn();
        return { executed: true, value };
      } finally {
        active = false;
      }
    },
  };
}

export function isSnapshotStale(
  connectionStatus: "connecting" | "connected" | "disconnected",
  hasSnapshot: boolean,
): boolean {
  return connectionStatus === "disconnected" && hasSnapshot;
}
