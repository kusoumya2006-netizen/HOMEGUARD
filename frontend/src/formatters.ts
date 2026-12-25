import type {
  ActiveParentStepView,
  ArrivalStatus,
  AuditLogSummary,
  DoorDeviceTelemetry,
  FsmState,
  MicState,
  VerificationStatus,
} from "./types.ts";

export function formatGreeting(now = new Date()): string {
  const hour = now.getHours();
  if (hour < 12) {
    return "Good morning";
  }
  if (hour < 17) {
    return "Good afternoon";
  }
  return "Good evening";
}

export function formatHeaderDate(now = new Date()): string {
  return now.toLocaleDateString(undefined, {
    weekday: "long",
    month: "long",
    day: "numeric",
  });
}

export interface ClockDisplayParts {
  timeMain: string;
  seconds: string;
  dayPeriod: string;
  dateLabel: string;
  timezoneLabel: string;
}

export function formatClockParts(now = new Date()): ClockDisplayParts {
  const timeParts = new Intl.DateTimeFormat(undefined, {
    hour: "numeric",
    minute: "2-digit",
    second: "2-digit",
    hour12: true,
  }).formatToParts(now);

  const getPart = (type: Intl.DateTimeFormatPartTypes): string =>
    timeParts.find((part) => part.type === type)?.value ?? "";

  const hour = getPart("hour") || String(now.getHours() % 12 || 12);
  const minute = getPart("minute") || String(now.getMinutes()).padStart(2, "0");
  const seconds = getPart("second") || String(now.getSeconds()).padStart(2, "0");
  const dayPeriod = (getPart("dayPeriod") || (now.getHours() >= 12 ? "PM" : "AM")).toUpperCase();

  const dateLabel = new Intl.DateTimeFormat(undefined, {
    weekday: "long",
    day: "numeric",
    month: "long",
    year: "numeric",
  }).format(now);

  const tzParts = new Intl.DateTimeFormat(undefined, {
    timeZoneName: "short",
  }).formatToParts(now);
  const shortTz = tzParts.find((part) => part.type === "timeZoneName")?.value;
  const resolvedTz = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const tzDisplay = (shortTz || resolvedTz || "LOCAL").toUpperCase();

  return {
    timeMain: `${hour}:${minute}`,
    seconds,
    dayPeriod,
    dateLabel,
    timezoneLabel: `Local time · ${tzDisplay}`,
  };
}

export function formatLocalTime(isoString: string | null | undefined): string {
  if (!isoString) {
    return "Not yet recorded";
  }
  const parsed = new Date(isoString);
  if (Number.isNaN(parsed.getTime())) {
    return isoString;
  }
  return parsed.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

export interface ArrivalPresentation {
  headline: string;
  detail: string;
  tone: "neutral" | "warn" | "ok";
  identityVerifiedLabel: string;
}

export function describeArrivalStatus(
  status: ArrivalStatus | null | undefined,
): ArrivalPresentation {
  if (status === "DOOR_OPEN_DETECTED") {
    return {
      headline: "Front door opened",
      detail: "Waiting for arrival confirmation before starting routine reminders.",
      tone: "warn",
      identityVerifiedLabel: "Identity not yet verified",
    };
  }
  if (status === "CHILD_SELF_CONFIRMED") {
    return {
      headline: "Child check-in received — identity not verified",
      detail:
        "Routine guidance has started based on child self-confirmation. Parent confirmation establishes identity.",
      tone: "warn",
      identityVerifiedLabel: "Child check-in only (not parent or sensor verified)",
    };
  }
  if (status === "PARENT_CONFIRMED") {
    return {
      headline: "Arrival confirmed by parent",
      detail: "Parent confirmation recorded for the current arrival session.",
      tone: "ok",
      identityVerifiedLabel: "Parent verified",
    };
  }
  if (status === "UNCONFIRMED_DISMISSED") {
    return {
      headline: "Arrival not confirmed",
      detail: "Arrival was dismissed or timed out, so routine prompts remain off.",
      tone: "neutral",
      identityVerifiedLabel: "Not confirmed",
    };
  }
  return {
    headline: "Quiet at home — waiting for arrival",
    detail: "No active arrival session right now.",
    tone: "neutral",
    identityVerifiedLabel: "No active arrival",
  };
}

export function describeFsmState(state: FsmState | null | undefined): string {
  switch (state) {
    case "ARRIVAL_CONFIRMATION":
      return "Waiting for arrival check-in";
    case "SESSION_ACTIVE":
    case "TASK_PROMPTING":
    case "AWAITING_COMPLETION":
    case "REMINDER_COOLDOWN":
    case "STEP_RESOLVED":
      return "Afternoon routine in progress";
    case "HELP_INTERRUPT":
      return "Paused for child help request";
    case "ESCALATED_HELP":
      return "Help request needs parent attention";
    case "STEP_CANNOT_COMPLETE":
    case "ESCALATED_UNVERIFIED":
      return "Routine step needs parent review";
    case "PARENT_PAUSED":
      return "Monitoring paused by parent";
    case "SESSION_COMPLETE":
      return "Routine finished";
    case "DEGRADED_RECOVERY_MODE":
      return "Storage recovery required";
    case "EMERGENCY_ACTIVE":
      return "Emergency alert active";
    case "IDLE":
    default:
      return "Ready for next arrival";
  }
}

export interface ProvenanceDisplay {
  label: string;
  description: string;
  tone: "sensor" | "parent" | "child" | "timer" | "unverified" | "pending";
}

export function describeVerificationProvenance(
  step: Pick<
    ActiveParentStepView,
    "verification_mode" | "verification_status" | "established_physical_fact"
  >,
): ProvenanceDisplay {
  if (step.verification_status === null) {
    return {
      label: "Pending",
      description: `Configured method: ${describeVerificationMode(step.verification_mode)}`,
      tone: "pending",
    };
  }
  if (step.verification_status === "SENSOR_VERIFIED") {
    return {
      label: "Sensor verified",
      description: step.established_physical_fact
        ? `Confirmed by physical sensor (${step.established_physical_fact})`
        : "Confirmed by dedicated physical sensor",
      tone: "sensor",
    };
  }
  if (step.verification_status === "PARENT_VERIFIED") {
    return {
      label: "Parent verified",
      description: "Marked verified by an authenticated parent or authorized caregiver",
      tone: "parent",
    };
  }
  if (step.verification_status === "CHILD_REPORTED") {
    return {
      label: "Child reported",
      description: "Self-reported by child — physical completion is not verified by a sensor",
      tone: "child",
    };
  }
  if (step.verification_status === "DURATION_ELAPSED") {
    return {
      label: "Duration elapsed",
      description: "Timer elapsed (unverified physical completion)",
      tone: "timer",
    };
  }
  return {
    label: "Unverified",
    description: "Completed or closed without physical or parent verification",
    tone: "unverified",
  };
}

export function describeVerificationMode(mode: VerificationStatus): string {
  switch (mode) {
    case "SENSOR_VERIFIED":
      return "Sensor verified";
    case "PARENT_VERIFIED":
      return "Parent verified";
    case "CHILD_REPORTED":
      return "Child reported";
    case "DURATION_ELAPSED":
      return "Duration elapsed";
    case "UNVERIFIED":
    default:
      return "Unverified";
  }
}

export function describeMicState(state: MicState | null | undefined): {
  label: string;
  detail: string;
} {
  switch (state) {
    case "HARDWARE_MUTED":
      return {
        label: "Microphone hardware muted",
        detail: "Entryway audio capture is disabled by hardware mute.",
      };
    case "STANDBY_WAKEWORD":
      return {
        label: "Listening locally for wake word",
        detail: "Rolling 2-second RAM buffer only; nothing is saved to disk.",
      };
    case "ACTIVE_LISTENING":
      return {
        label: "Listening locally in memory",
        detail: "Bounded local turn buffer; zero audio written to disk.",
      };
    case "PROCESSING_LOCAL":
      return {
        label: "Understanding locally",
        detail: "Local-only speech understanding; buffer clears immediately afterward.",
      };
    case "AUDIO_FAULT":
      return {
        label: "Audio device needs attention",
        detail: "Local audio input reported a fault; fallback static prompts active.",
      };
    case "CAPTURE_INACTIVE":
    default:
      return {
        label: "Microphone inactive",
        detail: "No audio is being captured; raw audio retention is always 0 seconds.",
      };
  }
}

export interface DoorDevicePresentation {
  badgeLabel: string;
  badgeClass: string;
  connectionLabel: string;
  sourceLabel: string;
  lockStateLabel: string;
  reconnectionLabel: string | null;
}

export function describeDoorDeviceTelemetry(
  device: DoorDeviceTelemetry | null | undefined,
): DoorDevicePresentation {
  if (!device) {
    return {
      badgeLabel: "Unknown",
      badgeClass: "hg-badge",
      connectionLabel: "Unknown",
      sourceLabel: "UNKNOWN",
      lockStateLabel: "UNKNOWN",
      reconnectionLabel: null,
    };
  }

  const sourceLabel = device.source === "PHYSICAL" ? "PHYSICAL" : device.source === "SIMULATED" ? "SIMULATED" : "UNKNOWN";
  const reconnectionLabel =
    device.connection_status === "reconnecting" || device.lock_state === "RECONNECTING"
      ? `Reconnecting${device.reconnect_attempts > 0 ? ` (attempt ${device.reconnect_attempts})` : ""}`
      : device.reconnect_attempts > 0
        ? `Recovered after ${device.reconnect_attempts} attempt(s)`
        : null;

  if (device.connection_status === "unavailable" || device.lock_state === "UNAVAILABLE") {
    return {
      badgeLabel: "Unavailable",
      badgeClass: "hg-badge hg-badge-warn",
      connectionLabel: "Unavailable",
      sourceLabel,
      lockStateLabel: "UNAVAILABLE",
      reconnectionLabel,
    };
  }
  if (device.connection_status === "disconnected") {
    return {
      badgeLabel: "Disconnected",
      badgeClass: "hg-badge hg-badge-danger",
      connectionLabel: "Disconnected",
      sourceLabel,
      lockStateLabel: device.lock_state,
      reconnectionLabel,
    };
  }
  if (device.connection_status === "reconnecting" || device.lock_state === "RECONNECTING") {
    return {
      badgeLabel: "Reconnecting",
      badgeClass: "hg-badge hg-badge-warn",
      connectionLabel: "Reconnecting",
      sourceLabel,
      lockStateLabel: "RECONNECTING",
      reconnectionLabel,
    };
  }
  if (device.stale || device.connection_status === "stale") {
    return {
      badgeLabel: "Stale state",
      badgeClass: "hg-badge hg-badge-warn",
      connectionLabel: "Stale",
      sourceLabel,
      lockStateLabel: device.lock_state,
      reconnectionLabel,
    };
  }
  if (device.connection_status === "unknown" || device.lock_state === "UNKNOWN" && device.adapter_type === "home_assistant") {
    return {
      badgeLabel: "Unknown",
      badgeClass: "hg-badge",
      connectionLabel: "Unknown",
      sourceLabel,
      lockStateLabel: device.lock_state,
      reconnectionLabel,
    };
  }

  return {
    badgeLabel: sourceLabel === "SIMULATED" ? "Connected · Simulated" : "Connected · Physical",
    badgeClass: sourceLabel === "SIMULATED" ? "hg-badge hg-badge-warn" : "hg-badge hg-badge-ok",
    connectionLabel: "Connected",
    sourceLabel,
    lockStateLabel: device.lock_state,
    reconnectionLabel,
  };
}

export function describeDoorHealth(health: string | null | undefined): string {
  const lowered = (health ?? "").toLowerCase();
  if (lowered === "healthy" || lowered === "ok") {
    return "Connected and responsive";
  }
  if (lowered === "degraded") {
    return "Intermittent connection";
  }
  if (lowered === "offline" || lowered === "stopped") {
    return "Offline";
  }
  if (lowered === "disabled") {
    return "Simulator disabled in appliance mode";
  }
  return "Status unavailable";
}

export interface AuditActivityPresentation {
  title: string;
  category: "arrival" | "safety" | "security";
  tone: "ok" | "warn" | "critical" | "neutral";
}

export function describeAuditEvent(entry: AuditLogSummary): AuditActivityPresentation {
  switch (entry.action) {
    case "CONFIRM_ARRIVAL":
    case "ARRIVAL_PARENT_CONFIRMED":
    case "PARENT_CONFIRMED":
      return { title: "Arrival confirmed by parent", category: "arrival", tone: "ok" };
    case "SKIP_OR_VERIFY_STEP":
    case "STEP_PARENT_OVERRIDE":
      return { title: "Parent updated routine step verification", category: "arrival", tone: "ok" };
    case "SESSION_PARENT_PAUSE":
      return { title: "Routine monitoring paused by parent", category: "arrival", tone: "warn" };
    case "SESSION_PARENT_RESUME":
      return { title: "Routine monitoring resumed by parent", category: "arrival", tone: "ok" };
    case "ROUTINE_STEP_UPSERT":
      return { title: "Routine step added or updated", category: "arrival", tone: "neutral" };
    case "ROUTINE_STEP_DELETED":
      return { title: "Routine step deleted by parent", category: "arrival", tone: "warn" };
    case "ROUTINE_STEP_DELETE":
      return {
        title:
          entry.outcome === "OK"
            ? "Routine step deleted"
            : "Routine step deletion blocked (historical evidence preserved)",
        category: "arrival",
        tone: entry.outcome === "OK" ? "warn" : "neutral",
      };
    case "ROUTINE_STEPS_REORDERED":
      return { title: "Routine steps reordered by parent", category: "arrival", tone: "neutral" };
    case "ACK_EMERGENCY":
      return { title: "Emergency alarm silenced locally by parent", category: "safety", tone: "warn" };
    case "EMERGENCY_CLEARED":
    case "CLEAR_EMERGENCY":
      return { title: "Emergency cleared by Admin Parent", category: "safety", tone: "ok" };
    case "OPERATIONAL_RECOVERY_AUTHORIZED":
      return { title: "Storage recovery authorized and reconciled", category: "safety", tone: "ok" };
    case "BACKUP_AND_RECOVERY":
    case "BACKUP_EXPORTED":
      return { title: "Encrypted local backup exported", category: "security", tone: "ok" };
    case "AUTH_LOGIN":
      return {
        title: entry.outcome === "OK" ? "Parent signed in" : "Unsuccessful sign-in blocked",
        category: "security",
        tone: entry.outcome === "OK" ? "neutral" : "warn",
      };
    case "AUTH_STEP_UP":
      return {
        title:
          entry.outcome === "OK"
            ? "Parent identity step-up verified"
            : "Step-up verification declined",
        category: "security",
        tone: entry.outcome === "OK" ? "neutral" : "warn",
      };
    case "AUTH_LOGOUT":
      return { title: "Parent signed out", category: "security", tone: "neutral" };
    case "ACCOUNT_CREATED":
      return { title: "Household account created", category: "security", tone: "neutral" };
    case "HOUSEHOLD_MEMBER_REMOVED":
      return { title: "Household member removed by Admin Parent", category: "security", tone: "warn" };
    case "TOTP_UPDATED":
      return { title: "Two-factor authenticator updated", category: "security", tone: "neutral" };
    case "DEV_PASSWORD_RESET":
      return { title: "Development password updated", category: "security", tone: "neutral" };
    default:
      return {
        title: entry.action.replaceAll("_", " ").toLowerCase(),
        category: "security",
        tone: entry.outcome === "OK" ? "neutral" : "warn",
      };
  }
}
