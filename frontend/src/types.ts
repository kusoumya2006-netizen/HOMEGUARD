export type ArrivalStatus =
  | "DOOR_OPEN_DETECTED"
  | "CHILD_SELF_CONFIRMED"
  | "PARENT_CONFIRMED"
  | "UNCONFIRMED_DISMISSED";

export type FsmState =
  | "IDLE"
  | "ARRIVAL_CONFIRMATION"
  | "SESSION_ACTIVE"
  | "TASK_PROMPTING"
  | "AWAITING_COMPLETION"
  | "REMINDER_COOLDOWN"
  | "HELP_INTERRUPT"
  | "STEP_RESOLVED"
  | "STEP_CANNOT_COMPLETE"
  | "ESCALATED_UNVERIFIED"
  | "ESCALATED_HELP"
  | "PARENT_PAUSED"
  | "SESSION_COMPLETE"
  | "DEGRADED_RECOVERY_MODE"
  | "EMERGENCY_ACTIVE";

export type VerificationStatus =
  | "SENSOR_VERIFIED"
  | "PARENT_VERIFIED"
  | "CHILD_REPORTED"
  | "DURATION_ELAPSED"
  | "UNVERIFIED";

export interface LatestDoorEvent {
  event_id: string;
  external_event_id: string;
  event_type: string;
  occurred_at_utc: string;
  disposition: string;
}

export interface DoorStateResponse {
  adapter_id: string;
  door_id: string;
  door_state: "OPEN" | "CLOSED" | "UNKNOWN";
  health_state: "HEALTHY" | "DEGRADED" | "OFFLINE" | "STOPPED";
  connected: boolean;
  last_heartbeat_utc: string | null;
  active_session_cooldown: boolean;
  latest_door_event: LatestDoorEvent | null;
}

export interface CompletedStepView {
  step_id: string;
  verification_status: VerificationStatus;
  reason: string | NoneOrString;
  completed_at_utc: string;
}

type NoneOrString = string | null;

export interface RoutineStepView {
  step_id: string;
  step_order: number;
  title: string;
  prompt_template: string;
  status: "pending" | "active" | "completed";
  verification_status: VerificationStatus | null;
  completed_at_utc: string | null;
}

export interface SessionStatusResponse {
  fsm_state: FsmState;
  arrival_status: ArrivalStatus | null;
  identity_verified: boolean;
  degraded_mode: boolean;
  degraded_error_code: string | null;
  session_id: string | null;
  current_step_id: string | null;
  current_step_title: string | null;
  current_prompt: string | null;
  completed_steps: CompletedStepView[];
  total_steps: number;
  routine_state: string;
  routine_steps: RoutineStepView[];
}

export interface HelpPromptView {
  clip_id: string;
  message: string;
  degraded: boolean;
  playback_mode: string;
}

export interface EmergencyStatusResponse {
  active: boolean;
  fsm_state: FsmState;
  preempted_from_state: FsmState | null;
  session_id: string | null;
  alarm_silenced: boolean;
  acknowledged_by: string | null;
  storage_unavailable: boolean;
  durable_persisted: boolean;
  alert_id: string | null;
  trigger_source: string | null;
  physical_hold_duration_ms: number | null;
  response_prompt: HelpPromptView | null;
}

export interface SafetyStateResponse {
  fsm_state: FsmState;
  help_active: boolean;
  help_escalated: boolean;
  degraded_mode: boolean;
  storage_unavailable: boolean;
  emergency: EmergencyStatusResponse;
  last_prompt: HelpPromptView | null;
  played_prompts: HelpPromptView[];
  supported_emergency_preemption_states: FsmState[];
  unsupported_mvp_states: FsmState[];
}

export interface DashboardSnapshot {
  session: SessionStatusResponse;
  safety: SafetyStateResponse;
  door: DoorStateResponse;
  fetchedAtIso: string;
}

export type ConnectionStatus = "connecting" | "connected" | "disconnected";

export type Role = "ADMIN_PARENT" | "CAREGIVER";

export type MicState =
  | "CAPTURE_INACTIVE"
  | "HARDWARE_MUTED"
  | "STANDBY_WAKEWORD"
  | "ACTIVE_LISTENING"
  | "PROCESSING_LOCAL"
  | "AUDIO_FAULT";

export type TotpStatus =
  | "NOT_ENROLLED"
  | "ENROLLMENT_REQUIRED"
  | "ENROLLMENT_PENDING"
  | "TOTP_ENABLED";

export interface ParentAuthSession {
  account_id: string;
  username: string;
  role: Role;
  csrf_token: string;
  step_up_valid: boolean;
  totp_enabled: boolean;
  totp_required?: boolean;
  totp_enrollment_pending?: boolean;
  totp_status?: TotpStatus;
  caregiver_accounts_enabled: boolean;
}

export interface ActiveParentStepView {
  step_id: string;
  step_order: number;
  title: string;
  verification_mode: VerificationStatus;
  verification_status: VerificationStatus | null;
  reason: string | null;
  sensor_id: string | null;
  expected_sensor_event: string | null;
  established_physical_fact: string | null;
  completed_at_utc: string | null;
}

export interface ActiveParentSnapshot {
  session_id: string | NoneOrString;
  fsm_state: FsmState;
  arrival_status: ArrivalStatus | null;
  identity_verified: boolean;
  degraded_mode: boolean;
  degraded_error_code: string | null;
  recovery_gate_state: string;
  current_step_id: string | null;
  routine_id: string | null;
  started_at_utc: string | null;
  ended_at_utc: string | null;
  emergency_active: boolean;
  preempted_from_state: FsmState | null;
  alarm_silenced: boolean;
  storage_unavailable: boolean;
  durable_persisted: boolean;
  alert_id: string | null;
  help_active: boolean;
  help_escalated: boolean;
  mic_state: MicState;
  door_adapter_health: string;
  latest_door_event: {
    event_id: string;
    event_type: string;
    disposition: string;
    occurred_at_utc: string;
  } | null;
  steps: ActiveParentStepView[];
}

export interface RoutineStepSpec {
  id: string;
  step_order: number;
  title: string;
  prompt_template: string;
  verification_mode: VerificationStatus;
  is_blocking: boolean;
  reminder_interval_sec: number;
  max_reminders: number;
  sensor_id: string | null;
  expected_sensor_event: string | null;
  established_physical_fact: string | null;
}

export interface RoutineDefinition {
  id: string;
  child_id: string;
  name: string;
  window_start_local: string;
  window_end_local: string;
  cutoff_local: string;
  active: boolean;
  steps: RoutineStepSpec[];
}

export interface AuditLogSummary {
  event_id: string;
  timestamp_utc: string;
  actor_id: string;
  actor_role: string;
  source_ip: string;
  action: string;
  target_id: string;
  outcome: string;
}

export interface AccountSummary {
  account_id: string;
  username: string;
  role: Role;
  active: boolean;
  totp_enabled: boolean;
  totp_required?: boolean;
  totp_status?: TotpStatus;
  created_at_utc: string;
}

export interface RemoveAccountResponse {
  account_id: string;
  username: string;
  role: Role;
  active: boolean;
  revoked_sessions: number;
  already_removed: boolean;
}

export interface PendingTotpSetup {
  pending_id: string;
  totp_provisioning_uri: string;
  manual_secret: string;
  totp_enabled: boolean;
  replacing_active: boolean;
  expires_in_seconds: number;
}

export interface ReadinessResponse {
  status: "ready" | "not_ready";
  service: string;
  version: string;
  phase: string;
  checks: {
    process: string;
    configuration: string;
    database: string;
    door_adapter: string;
    speech_pipeline: string;
    lan_security: string;
  };
  database_ready: boolean;
  recovery_ready: boolean;
  capacity_ok: boolean;
  lan_exposure_allowed: boolean;
}

export type DashboardTab =
  | "home"
  | "routine"
  | "safety"
  | "activity"
  | "settings"
  | "diagnostics";

export interface LiveStreamEventItem {
  id: string;
  eventType: string;
  receivedAtIso: string;
}
