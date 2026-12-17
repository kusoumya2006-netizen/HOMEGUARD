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

export interface PollTimingInput {
  configError: boolean;
  authenticated: boolean;
  sseConnected: boolean;
  consecutiveFailures: number;
  viewingDiagnostics: boolean;
}

export const AUTH_POLL_INTERVAL_MS = 4000;
export const SSE_STANDBY_POLL_INTERVAL_MS = 12000;
export const UNAUTH_READINESS_INTERVAL_MS = 15000;
export const MAX_BACKOFF_DELAY_MS = 30000;

export function computeNextPollDelayMs(input: PollTimingInput): number | null {
  if (input.configError) {
    return null;
  }
  if (input.consecutiveFailures > 0) {
    const step = Math.min(input.consecutiveFailures - 1, 4);
    return Math.min(3000 * 2 ** step, MAX_BACKOFF_DELAY_MS);
  }
  if (input.authenticated) {
    return input.sseConnected ? SSE_STANDBY_POLL_INTERVAL_MS : AUTH_POLL_INTERVAL_MS;
  }
  if (input.viewingDiagnostics) {
    return AUTH_POLL_INTERVAL_MS;
  }
  return UNAUTH_READINESS_INTERVAL_MS;
}

export function isSnapshotStale(
  connectionStatus: "connecting" | "connected" | "disconnected",
  hasSnapshot: boolean,
): boolean {
  return connectionStatus === "disconnected" && hasSnapshot;
}
