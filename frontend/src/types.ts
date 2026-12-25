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
  is_demo?: boolean;
}

export type PublicDemoActionName =
  | "simulate_door_open"
  | "confirm_child"
  | "confirm_parent"
  | "disconnect_device"
  | "reconnect_device"
  | "complete_task_voice"
  | "trigger_help"
  | "resolve_help"
  | "smart_home_disconnect"
  | "smart_home_reconnect"
  | "trigger_night_routine";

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

export interface DoorDeviceTelemetry {
  adapter_id: string;
  adapter_type: string;
  entity_id: string | null;
  door_entity_id: string | null;
  device_name: string;
  connection_status: "connected" | "disconnected" | "unavailable" | "reconnecting" | "stale" | "unknown";
  health_state: "HEALTHY" | "DEGRADED" | "OFFLINE" | "STOPPED";
  lock_state: string;
  door_state: "OPEN" | "CLOSED" | "UNKNOWN";
  battery_level: number | null;
  source: "SIMULATED" | "PHYSICAL" | "UNKNOWN";
  raw_source: string;
  last_event_utc: string | null;
  last_heartbeat_utc: string | null;
  last_error_code: string | null;
  last_error_detail: string | null;
  reconnect_attempts: number;
  stale: boolean;
  monitoring_only: boolean;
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
  door_device?: DoorDeviceTelemetry | null;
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
  | "overview"
  | "security"
  | "environment"
  | "safety"
  | "automations"
  | "devices"
  | "companion"
  | "settings"
  | "home"
  | "routine"
  | "smart_home"
  | "operations"
  | "family"
  | "activity"
  | "diagnostics"
  | "experience";

export interface LiveStreamEventItem {
  id: string;
  eventType: string;
  receivedAtIso: string;
}

export interface ExperienceStageExplanation {
  index: number;
  stage_key: string;
  title: string;
  what_happened: string;
  component: string;
  state_change: string;
  why_decision: string;
  next_step: string;
  fsm_state: FsmState;
  arrival_status: ArrivalStatus | null;
  timestamp_utc: string;
}

export interface ExperienceFsmTransition {
  from_state: FsmState | null;
  to_state: FsmState;
  trigger: string;
  timestamp_utc: string;
}

export interface ExperienceAuditInsight {
  event_id: string;
  timestamp_utc: string;
  action: string;
  actor_role: string;
  outcome: string;
  explanation: string;
}

export interface ExperienceDemoStep {
  step_id: string;
  step_order: number;
  title: string;
  prompt_template: string;
  verification_mode: VerificationStatus;
  status: "pending" | "active" | "completed";
  verification_status: VerificationStatus | null;
  completed_at_utc: string | null;
}

export interface VirtualHardwareEventItem {
  id: string;
  simulated: boolean;
  event_source: string;
  timestamp_utc: string;
  adapter_status: string;
  processing_result: string;
  fsm_transition: string;
}

export interface VirtualHardwareLabState {
  simulated_only: boolean;
  notice: string;
  aiphone: {
    device_label: string;
    state: "IDLE" | "INCOMING_CALL" | "ACCEPTED" | "ENDED" | "UNAVAILABLE" | "RECOVERED";
    intercom_isolated: boolean;
    last_event_utc: string | null;
  };
  switchbot: {
    device_label: string;
    adapter_id: string;
    lock_state: "LOCKED" | "UNLOCKED";
    door_state: "OPEN" | "CLOSED" | "UNKNOWN";
    connected: boolean;
    health_state: string;
    last_error_code: string | null;
    uses_door_adapter_port: boolean;
  };
  events: VirtualHardwareEventItem[];
}

export interface ExperienceDemoState {
  isolated: boolean;
  data_boundary: string;
  paused_by_user: boolean;
  fsm_state: FsmState;
  arrival_status: ArrivalStatus | null;
  identity_verified: boolean;
  session_id: string | null;
  current_step_id: string | null;
  current_step_title: string | null;
  routine_steps: ExperienceDemoStep[];
  help_active: boolean;
  emergency_active: boolean;
  alarm_silenced: boolean;
  emergency_alert_id: string | null;
  door_adapter: {
    adapter_id: string;
    health_state: string;
    connected: boolean;
    door_state: string;
    error_code: string | null;
  };
  current_stage: ExperienceStageExplanation | null;
  stage_history: ExperienceStageExplanation[];
  fsm_transitions: ExperienceFsmTransition[];
  audit_insights: ExperienceAuditInsight[];
  hardware_lab?: VirtualHardwareLabState;
  recommended_next_action: { action: string; label: string };
}

export interface ArchitectureModuleItem {
  id: string;
  title: string;
  layer: string;
  status: string;
  beginner_summary: string;
  technical_summary: string;
  why_exists: string;
  interactions: string;
  real_example: string;
  safety_boundary: string;
  source_files: string[];
}

export interface ExperienceArchitectureResponse {
  modules: ArchitectureModuleItem[];
  verification_categories: Array<{ code: string; label: string; rule: string }>;
  grounded_docs: string[];
  physical_hardware_note: string;
}

export interface GuidePresentationChapter {
  chapter: string;
  status: string;
  summary: string;
}

export interface GuideResponse {
  ai_generated_label: string;
  offline_fallback_used: boolean;
  cloud_ai_used: boolean;
  section: string;
  skill_level: "beginner" | "technical";
  presentation_mode: boolean;
  refused_for_safety: boolean;
  answer: string;
  grounded_sources: string[];
  suggested_questions: string[];
  recommended_demo_action: { action: string; label: string } | null;
  presentation_chapters: GuidePresentationChapter[];
  safety_boundary_note: string;
}

export interface SessionHistoryItem {
  session_id: string;
  routine_id: string;
  routine_name: string;
  arrival_status: ArrivalStatus;
  fsm_state: FsmState;
  started_at_utc: string;
  ended_at_utc: string | null;
  completed_step_count: number;
  session_event_count: number;
  protected_by_audit_history: boolean;
}

export interface PrivacyOverviewResponse {
  counts: {
    active_routines: number;
    archived_routines: number;
    sessions_preserved: number;
    immutable_audit_events: number;
    active_accounts: number;
  };
  zero_transcript_mode: boolean;
  transcript_ttl_days: number;
  encryption: string;
  demo_separation: string;
  never_logged_or_retained: string[];
  stored_categories: Array<{
    category: string;
    purpose: string;
    deletable: string;
  }>;
}

export interface HouseholdCleanupResponse {
  status: string;
  deactivated_caregivers: string[];
  revoked_sessions: number;
  archived_routines: string[];
  scrubbed_expired_transcript_rows: number;
  preserved: string[];
}

export type GmailConnectionStatus =
  | "DISCONNECTED"
  | "CONNECTED"
  | "TOKEN_EXPIRED"
  | "REVOKED"
  | "ERROR";

export type TaskWeekday =
  | "MONDAY"
  | "TUESDAY"
  | "WEDNESDAY"
  | "THURSDAY"
  | "FRIDAY"
  | "SATURDAY"
  | "SUNDAY"
  | "UNSCHEDULED";

export type RecurrencePattern = "ONCE" | "WEEKLY" | "WEEKDAYS" | "DAILY";
export type ChoreRecurrencePattern = RecurrencePattern | "CUSTOM";

export type ExtractionConfidence = "HIGH" | "MEDIUM" | "LOW";

export interface GmailTrustedSenderView {
  id: string;
  account_id: string;
  email_address: string;
  label: string;
  can_send_incoming: boolean;
  can_receive_notifications: boolean;
  added_by: string;
  created_at_utc: string;
}

export interface GmailProcessedMessageView {
  id: string;
  account_id: string;
  gmail_message_id: string;
  rfc_message_id: string | null;
  sender: string;
  recipient: string;
  subject: string;
  received_at: string;
  sender_verified: boolean;
  processing_status:
    | "ACCEPTED"
    | "IGNORED_UNTRUSTED_SENDER"
    | "DUPLICATE_SKIPPED"
    | "INVALID_METADATA";
  urgency_level: "LOW" | "NORMAL" | "HIGH" | "CRITICAL";
  event_id: string;
  processed_at: string;
}

export interface GmailNotificationLogView {
  id: string;
  account_id: string;
  notification_type: string;
  dedup_key: string;
  recipient: string;
  sender_email: string;
  subject: string;
  rfc_message_id: string;
  gmail_message_id: string | null;
  delivery_status: "SENT" | "FAILED" | "SKIPPED_DUPLICATE" | "RATE_LIMITED";
  attempt_count: number;
  error_code: string | null;
  error_detail: string | null;
  sent_at: string;
}

export interface GmailEventsOverviewResponse {
  processed_messages: GmailProcessedMessageView[];
  notification_logs: GmailNotificationLogView[];
  trusted_senders: GmailTrustedSenderView[];
  authorized_recipients: string[];
}

export interface GmailStatusResponse {
  oauth_configured: boolean;
  dedicated_account_email?: string;
  required_scope: string;
  required_scopes?: string[];
  redirect_uri: string;
  setup_requirements: string[];
  status: GmailConnectionStatus;
  account_email?: string | null;
  granted_scope: string | null;
  token_expires_at_utc: string | null;
  account_hint: string | null;
  last_history_id?: string | null;
  connected_at?: string | null;
  last_sync_at_utc: string | null;
  last_sync_status: string | null;
  last_error_code: string | null;
  authorize_trusted_content_retrieval?: boolean;
  content_retrieval_note?: string;
  trusted_senders?: GmailTrustedSenderView[];
  authorized_recipients?: string[];
}

export interface ProposedWeeklyTask {
  id: string;
  source_message_id: string | null;
  source_reference: string;
  title: string;
  description: string;
  category: string;
  activity_kind: "DEADLINE" | "SCHEDULED_ACTIVITY";
  weekday: TaskWeekday;
  due_date_local: string | null;
  scheduled_time_local: string | null;
  duration_minutes: number;
  recurrence: RecurrencePattern;
  confidence: ExtractionConfidence;
  ambiguity_note: string | null;
  status: "PROPOSED" | "APPROVED" | "REJECTED";
  approved_routine_id: string | null;
  approved_step_id: string | null;
  extracted_at_utc: string;
  reviewed_at_utc: string | null;
}

export interface WeeklyScheduleConflict {
  weekday: TaskWeekday;
  task_a_id: string;
  task_a_title: string;
  task_b_id: string;
  task_b_title: string;
  time_range: string;
  reason: string;
}

export interface WeeklyPlacementSuggestion {
  task_id: string;
  suggested_weekday: TaskWeekday;
  suggested_time_local: string;
  reason: string;
}

export interface WeeklyPlanResponse {
  grouped_by_weekday: Record<string, ProposedWeeklyTask[]>;
  pending_approvals: ProposedWeeklyTask[];
  approved_tasks: ProposedWeeklyTask[];
  recurring_tasks: ProposedWeeklyTask[];
  conflicts: WeeklyScheduleConflict[];
  suggestions: WeeklyPlacementSuggestion[];
}

export type FamilyMemberRole =
  | "ADMIN_PARENT"
  | "ADULT"
  | "CAREGIVER"
  | "CHILD"
  | "GRANDPARENT"
  | "GUEST";

export interface HouseholdProfile {
  id: string;
  name: string;
  locale: string;
  timezone_name: string;
  created_at_utc: string;
  updated_at_utc: string;
}

export interface FamilyMember {
  id: string;
  household_id: string;
  display_name: string;
  member_role: FamilyMemberRole;
  linked_account_id: string | null;
  birthday_mm_dd: string | null;
  preferences: Record<string, unknown>;
  private_notes: string | null;
  visibility_scope: "HOUSEHOLD_SHARED" | "PARENT_PRIVATE";
  active: boolean;
  created_at_utc: string;
}

export interface HouseholdAnnouncement {
  id: string;
  household_id: string;
  author_account_id: string;
  title: string;
  body: string;
  audience: "ALL_MEMBERS" | "ADULTS_ONLY" | "CHILDREN";
  pinned: boolean;
  created_at_utc: string;
}

export interface ImportantDateItem {
  id: string;
  household_id: string;
  title: string;
  date_mm_dd: string;
  full_date_local: string | null;
  category: "BIRTHDAY" | "SCHOOL_HOLIDAY" | "APPOINTMENT" | "FAMILY_EVENT";
  member_id: string | null;
  visibility_scope: "HOUSEHOLD_SHARED" | "PARENT_PRIVATE";
  created_at_utc: string;
  event_time_local?: string | null;
  location?: string | null;
  description?: string | null;
  source_type?: string;
  source_reference?: string | null;
}

export interface HouseholdChore {
  id: string;
  household_id: string;
  title: string;
  assigned_member_id: string | null;
  assigned_member_name: string;
  recurrence: ChoreRecurrencePattern;
  weekday: string;
  age_appropriate_note: string | null;
  due_date_local: string | null;
  status: "PENDING" | "COMPLETED";
  reminder_count: number;
  max_reminders: number;
  completed_at_utc: string | null;
  completed_by: string | null;
  created_at_utc: string;
  occurrence_id?: string | null;
  occurrence_date_local?: string | null;
  verification_status?: VerificationStatus | null;
  scheduled_today?: boolean;
  recurrence_days?: string | null;
  interval_days?: number;
  description?: string | null;
  priority?: IntelPriority;
  category?: string;
  task_audience?: "ADULT" | "KID";
  source_type?: string;
  source_reference?: string | null;
}

export interface ChoreOccurrenceItem {
  id: string;
  chore_id: string;
  household_id: string;
  title: string;
  assigned_member_name: string;
  recurrence: ChoreRecurrencePattern;
  occurrence_date_local: string;
  status: "PENDING" | "COMPLETED";
  verification_status: VerificationStatus | null;
  completed_at_utc: string | null;
  completed_by: string | null;
  created_at_utc: string;
}

export interface HouseholdResourceItem {
  id: string;
  household_id: string;
  name: string;
  category: "GROCERY" | "PANTRY" | "ESSENTIAL";
  quantity: number;
  unit: string;
  low_stock_threshold: number;
  expires_on_local: string | null;
  is_recurring: boolean;
  in_shopping_list: boolean;
  low_stock: boolean;
  updated_at_utc: string;
}

export interface HouseholdMemoryEntry {
  id: string;
  household_id: string;
  owner_account_id: string;
  category:
    | "PREFERENCE"
    | "HOUSEHOLD_INSTRUCTION"
    | "APPLIANCE_INFO"
    | "IMPORTANT_DATE"
    | "MAINTENANCE_NOTE"
    | "ROUTINE_NOTE";
  title: string;
  content: string;
  visibility_scope: "HOUSEHOLD_SHARED" | "PARENT_PRIVATE";
  active: boolean;
  created_at_utc: string;
  updated_at_utc: string;
}

export interface MaintenanceReminder {
  id: string;
  household_id: string;
  title: string;
  area: string;
  interval_days: number;
  next_due_local: string;
  status: "PENDING" | "COMPLETED";
  last_completed_utc: string | null;
}

export interface HouseholdOverviewResponse {
  household: HouseholdProfile;
  members: FamilyMember[];
  announcements: HouseholdAnnouncement[];
  important_dates: ImportantDateItem[];
  chores: HouseholdChore[];
  chore_history?: ChoreOccurrenceItem[];
  resources: HouseholdResourceItem[];
  memories: HouseholdMemoryEntry[];
  maintenance: MaintenanceReminder[];
}

export interface HomeOperationDevice {
  entity_id: string;
  name: string;
  domain: string;
  state: string;
  source: string;
  controllable: boolean;
  available: boolean;
  attributes: Record<string, unknown>;
  last_updated_utc: string;
}

export interface OperationsDevicesResponse {
  configured: boolean;
  connected: boolean;
  mode: string;
  detail: string;
  devices: HomeOperationDevice[];
  maintenance: MaintenanceReminder[];
  door_device?: DoorDeviceTelemetry | null;
}

export interface ProactiveRecommendation {
  id: string;
  category: string;
  urgency: "high" | "medium" | "low";
  title: string;
  why: string;
  suggested_action_label: string;
  requires_confirmation: boolean;
  confirmed_fact: boolean;
  action_kind: string | null;
  action_payload: Record<string, unknown> | null;
}

export interface HouseholdBriefingResponse {
  horizon: "morning" | "afternoon" | "evening" | "weekly";
  headline: string;
  summary: string;
  confirmed_facts: string[];
  recommendations: ProactiveRecommendation[];
  schedule_conflicts: Array<Record<string, string>>;
  engine_used: "ollama_local" | "deterministic_fallback";
  model_name: string;
  generated_at_utc: string;
}

export interface CompanionChatResponse {
  reply: string;
  engine_used: "ollama_local" | "deterministic_fallback";
  model_name: string;
  offline_fallback_used: boolean;
  cloud_ai_used: boolean;
  memory_hits: number;
  proposed_action: Record<string, unknown> | null;
  executed_action: Record<string, unknown> | null;
  safety_note: string;
  briefing_horizon?: string;
  recommendations?: ProactiveRecommendation[];
}

export interface NasStatusResponse {
  configured: boolean;
  connected: boolean;
  writable: boolean;
  status: "NOT_CONFIGURED" | "DISCONNECTED" | "READ_ONLY" | "CONNECTED";
  host: string | null;
  share_name: string;
  mount_path: string | null;
  dedicated_account: string;
  free_bytes: number | null;
  total_bytes: number | null;
  category_counts: Record<string, number>;
  detail: string;
}

export interface NasSyncResult {
  synced_files: number;
  verified_bundles: number;
  destination_dir: string;
  last_synced_utc: string;
}

export interface GatewayStatusResponse {
  offline_mode: boolean;
  allow_outbound_integrations: boolean;
  allowed_external_hosts: string[];
  local_ai: {
    available: boolean;
    provider: string;
    model_name: string;
    model_installed: boolean;
    detail: string;
    apple_silicon_gpu?: boolean;
    acceleration_detail?: string;
  };
  home_assistant: {
    configured: boolean;
    connected: boolean;
    mode: string;
    detail: string;
  };
  gmail_status: GmailConnectionStatus;
  nas_status?: NasStatusResponse["status"];
  architecture_status: string;
}

export type IntelligenceExceptionCategory = "ARRIVAL" | "ROUTINE" | "SYSTEM";
export type IntelligenceSeverity = "INFO" | "WARNING" | "HIGH" | "CRITICAL";
export type IntelligenceExceptionStatus = "OPEN" | "ACKNOWLEDGED" | "RESOLVED" | "DISMISSED";
export type StepConditionType =
  | "ALWAYS"
  | "ARRIVAL_CONFIRMED"
  | "PARENT_CONFIRMED"
  | "PREREQUISITE_COMPLETED";

export interface SignalConflictView {
  code: string;
  severity: IntelligenceSeverity | string;
  summary: string;
  explanation: string;
  evidence: Record<string, unknown>;
}

export interface CorrelatedHouseholdSignalsView {
  correlation_key: string;
  active_session_id: string | null;
  summary: string;
  explanation: string;
  conflicts: SignalConflictView[];
  associated_signals: Record<string, unknown>;
  duplicate_or_replay_count: number;
  offline_event_detected: boolean;
  late_confirmation_detected: boolean;
}

export interface RoutineStepDependencyView {
  step_id: string;
  step_order: number;
  title: string;
  verification_mode: VerificationStatus;
  completed: boolean;
  verification_status: VerificationStatus | null;
  blocked: boolean;
  blocked_reason: string | null;
  depends_on_step_id: string | null;
  requires_parent_confirmation: boolean;
  overdue: boolean;
  overdue_seconds: number;
  reminder_attempts: number;
  max_reminders: number;
  completed_at_utc?: string | null;
}

export interface HouseholdPolicyView {
  policy_id: string;
  require_parent_confirm_for_routine: boolean;
  arrival_confirm_timeout_sec: number;
  routine_overdue_threshold_sec: number;
  reminder_interval_sec: number;
  max_reminders: number;
  auto_start_routine_on_confirmed_arrival: boolean;
  auto_escalate_unconfirmed_arrival: boolean;
  auto_pause_blocked_routine: boolean;
  allow_automatic_unlock: boolean;
  notification_preferences: Record<string, boolean>;
  device_permissions: Record<string, unknown>;
  emergency_rules: Record<string, unknown>;
  privacy_mode: string;
  session_retention_days: number;
  updated_at_utc: string;
  updated_by: string;
}

export interface HouseholdExceptionView {
  id: string;
  dedup_key: string;
  category: IntelligenceExceptionCategory;
  code: string;
  severity: IntelligenceSeverity;
  session_id: string | null;
  entity_id: string | null;
  step_id: string | null;
  reason: string;
  evidence: Record<string, unknown>;
  recommended_action: string;
  status: IntelligenceExceptionStatus;
  parent_notified: boolean;
  detected_at_utc: string;
  updated_at_utc: string;
  resolved_at_utc: string | null;
  resolved_by: string | null;
  resolution_note: string | null;
}

export interface OrchestratedActionView {
  id: string;
  idempotency_key: string;
  action_type: string;
  trigger_condition: string;
  supporting_evidence: Record<string, unknown>;
  authorization_policy: string;
  session_id: string | null;
  step_id: string | null;
  exception_id: string | null;
  status: string;
  failure_reason: string | null;
  created_at_utc: string;
  executed_at_utc: string | null;
  decided_by: string | null;
}

export interface IntelligenceDecisionView {
  id: string;
  session_id: string | null;
  correlation_key: string;
  decision_kind: string;
  summary: string;
  explanation: string;
  evidence: Record<string, unknown>;
  signals: Record<string, unknown>;
  outcome: string;
  created_at_utc: string;
}

export interface ContextEvaluationSummaryView {
  evaluated_at_utc: string;
  correlation: CorrelatedHouseholdSignalsView;
  step_statuses: RoutineStepDependencyView[];
  open_exceptions: HouseholdExceptionView[];
  recent_actions: OrchestratedActionView[];
  recent_decisions: IntelligenceDecisionView[];
  policy: HouseholdPolicyView;
}

export interface UpdatePolicyPayload {
  require_parent_confirm_for_routine?: boolean;
  allow_automatic_unlock?: boolean;
  arrival_confirm_timeout_sec?: number;
  routine_overdue_threshold_sec?: number;
  reminder_interval_sec?: number;
  max_reminders?: number;
  auto_start_routine_on_confirmed_arrival?: boolean;
  auto_escalate_unconfirmed_arrival?: boolean;
  auto_pause_blocked_routine?: boolean;
  privacy_mode?: string;
  session_retention_days?: number;
  notification_preferences?: Record<string, boolean>;
}

export interface UpsertStepRulePayload {
  depends_on_step_id?: string | null;
  requires_parent_confirmation: boolean;
  overdue_after_sec: number;
  condition_type: StepConditionType;
  condition_value?: Record<string, unknown>;
}

export type SmartDeviceType =
  | "LIGHT"
  | "SWITCH"
  | "PLUG"
  | "SENSOR"
  | "LOCK"
  | "CLIMATE"
  | "SCENE";

export type SmartDeviceProvider = "HOME_ASSISTANT" | "MATTER" | "SIMULATOR";

export type SmartCommandName =
  | "turn_on"
  | "turn_off"
  | "toggle"
  | "set_brightness"
  | "set_color_temp";

export type SmartAutomationTrigger =
  | "CHILD_ARRIVAL"
  | "NIGHT_ROUTINE"
  | "EMERGENCY"
  | "DEVICE_DISCONNECTED";

export interface SmartDeviceView {
  id: string;
  external_entity_id: string;
  name: string;
  room: string;
  device_type: SmartDeviceType;
  provider: SmartDeviceProvider;
  capabilities: string[];
  online: boolean;
  power_state: string;
  brightness_pct: number | null;
  color_temp_kelvin: number | null;
  attributes: Record<string, unknown>;
  parent_controllable: boolean;
  caregiver_controllable: boolean;
  automation_allowed: boolean;
  manual_override_active: boolean;
  manual_override_until_utc: string | null;
  consecutive_failures: number;
  last_error_code: string | null;
  last_error_detail: string | null;
  last_communicated_utc: string;
  updated_at_utc: string;
}

export interface SmartRoomPermissionView {
  room: string;
  automation_enabled: boolean;
  caregiver_control_allowed: boolean;
  max_brightness_pct: number;
  emergency_override_allowed: boolean;
  updated_at_utc: string;
  updated_by: string;
}

export interface SmartRoomGroupView {
  room: string;
  devices: SmartDeviceView[];
  lights_total: number;
  lights_on: number;
  online_count: number;
  permission: SmartRoomPermissionView;
}

export interface SmartAutomationRuleView {
  id: string;
  name: string;
  trigger_type: SmartAutomationTrigger;
  target_room: string | null;
  target_device_id: string | null;
  action_payload: Record<string, unknown>;
  enabled: boolean;
  respect_manual_override: boolean;
  updated_at_utc: string;
  updated_by: string;
}

export interface SmartDeviceEventView {
  id: string;
  device_id: string;
  event_type: string;
  source: string;
  summary: string;
  details: Record<string, unknown>;
  outcome: "OK" | "DENIED" | "FAILED" | "SKIPPED";
  created_at_utc: string;
}

export interface AdapterConnectionStatusView {
  provider: SmartDeviceProvider;
  configured: boolean;
  connected: boolean;
  mode: string;
  detail: string;
}

export interface SmartHomeOverviewResponse {
  providers: AdapterConnectionStatusView[];
  rooms: SmartRoomGroupView[];
  devices: SmartDeviceView[];
  automations: SmartAutomationRuleView[];
  recent_events: SmartDeviceEventView[];
  offline_devices: SmartDeviceView[];
}

export interface RegisterSmartDevicePayload {
  external_entity_id: string;
  name: string;
  room: string;
  device_type: SmartDeviceType;
  provider: SmartDeviceProvider;
  capabilities: string[];
}

export interface SmartDeviceCommandPayload {
  action: SmartCommandName;
  brightness_pct?: number | null;
  color_temp_kelvin?: number | null;
  mark_manual_override?: boolean;
}

export type HaConnectionStatus =
  | "DISCONNECTED"
  | "CONNECTING"
  | "CONNECTED"
  | "RECONNECTING"
  | "AUTH_FAILED"
  | "ERROR";

export type HaEntityCategory =
  | "DOOR"
  | "MOTION"
  | "OCCUPANCY"
  | "LOCK"
  | "SWITCH"
  | "CLIMATE"
  | "LIGHT"
  | "WEATHER"
  | "AVAILABILITY"
  | "SENSOR"
  | "DEVICE";

export interface HaClimateControlPayload {
  action:
    | "set_hvac_mode"
    | "set_temperature"
    | "set_fan_mode"
    | "set_swing_mode"
    | "set_swing_horizontal_mode"
    | "set_preset_mode"
    | "set_humidity"
    | "turn_on"
    | "turn_off"
    | "toggle";
  hvac_mode?: string | null;
  temperature?: number | null;
  target_temp_low?: number | null;
  target_temp_high?: number | null;
  fan_mode?: string | null;
  swing_mode?: string | null;
  swing_horizontal_mode?: string | null;
  preset_mode?: string | null;
  humidity?: number | null;
}

export interface HaLightControlPayload {
  action: "turn_on" | "turn_off" | "toggle";
  brightness_pct?: number | null;
  color_temp_kelvin?: number | null;
  rgb_color?: number[] | null;
  hs_color?: number[] | null;
  effect?: string | null;
  transition?: number | null;
}

export interface HomeAssistantSwitchDeviceView {
  entity_id: string;
  friendly_name: string;
  state: string;
  online: boolean;
  device_class: string | null;
  is_meross_candidate: boolean;
  allowlisted: boolean;
  last_updated_utc: string | null;
  room?: string;
  role_kind?: "PLUG" | "AC_POWER" | "SWITCH";
  signal_strength_pct?: number | null;
  paired_light_id?: string | null;
  power_kw?: number | null;
  energy_kwh_today?: number | null;
  supported_actions?: string[];
  last_error_code?: string | null;
  last_error_detail?: string | null;
  source: "HOME_ASSISTANT";
}

export interface HomeAssistantClimateDeviceView {
  entity_id: string;
  friendly_name: string;
  state: string;
  hvac_action: string | null;
  current_temperature: number | null;
  target_temperature: number | null;
  min_temp: number;
  max_temp: number;
  target_temp_step: number;
  temperature_unit: string;
  hvac_modes: string[];
  fan_mode: string | null;
  fan_modes: string[];
  swing_mode: string | null;
  swing_modes: string[];
  humidity_pct: number | null;
  outside_temperature: number | null;
  power_kw: number | null;
  energy_kwh_today: number | null;
  paired_power_switch_id: string | null;
  online: boolean;
  allowlisted: boolean;
  last_updated_utc: string | null;
  room?: string;
  target_temp_low?: number | null;
  target_temp_high?: number | null;
  target_humidity_pct?: number | null;
  preset_mode?: string | null;
  preset_modes?: string[];
  swing_horizontal_mode?: string | null;
  swing_horizontal_modes?: string[];
  supported_features?: number;
  supports_target_temperature?: boolean;
  supports_temperature_range?: boolean;
  supports_target_humidity?: boolean;
  supports_fan_mode?: boolean;
  supports_preset_mode?: boolean;
  supports_swing_mode?: boolean;
  supports_swing_horizontal_mode?: boolean;
  supports_turn_off?: boolean;
  supports_turn_on?: boolean;
  paired_power_switch_state?: string | null;
  paired_power_switch_allowlisted?: boolean;
  last_error_code?: string | null;
  last_error_detail?: string | null;
  source: "HOME_ASSISTANT";
}

export interface HomeAssistantLightDeviceView {
  entity_id: string;
  friendly_name: string;
  state: string;
  online: boolean;
  brightness_pct: number | null;
  color_mode: string | null;
  supported_color_modes: string[];
  allowlisted: boolean;
  last_updated_utc: string | null;
  room?: string;
  color_temp_kelvin?: number | null;
  min_color_temp_kelvin?: number | null;
  max_color_temp_kelvin?: number | null;
  rgb_color?: number[] | null;
  hs_color?: number[] | null;
  effect?: string | null;
  effect_list?: string[];
  supported_features?: number;
  supports_brightness?: boolean;
  supports_color_temp?: boolean;
  supports_color?: boolean;
  supports_effect?: boolean;
  paired_switch_id?: string | null;
  last_error_code?: string | null;
  last_error_detail?: string | null;
  source: "HOME_ASSISTANT";
}

export interface HomeAssistantLockDeviceView {
  entity_id: string;
  friendly_name: string;
  state: string;
  online: boolean;
  room: string;
  door_entity_id: string | null;
  door_state: string | null;
  door_last_changed_utc: string | null;
  battery_pct: number | null;
  half_locked: boolean | null;
  unclosed_alarm: boolean;
  unlocked_alarm: boolean;
  auto_lock_paused: boolean | null;
  calibrated: boolean | null;
  keypad_entity_prefix: string | null;
  keypad_battery_pct: number | null;
  keypad_duress_alarm: boolean;
  keypad_tamper: boolean;
  keypad_lockout_alarm: boolean;
  keypad_high_temp_alarm: boolean;
  keypad_low_temp_alarm: boolean;
  keypad_pir_level: number | null;
  keypad_doorbell_utc: string | null;
  bt_proxy_entities: string[];
  bt_proxy_status_note: string | null;
  allowlisted: boolean;
  monitoring_only: boolean;
  availability_status:
    | "OPERATIONAL"
    | "DEVICE_UNAVAILABLE"
    | "ENTITY_TEMPORARILY_UNAVAILABLE"
    | "INTEGRATION_DISCONNECTED"
    | "EXCLUDED_BY_POLICY";
  supported_actions: string[];
  last_error_code: string | null;
  last_error_detail: string | null;
  last_updated_utc: string | null;
  source: "HOME_ASSISTANT";
}

export interface HomeAssistantSafetyAlertView {
  alert_key: string;
  entity_id: string;
  friendly_name: string;
  room: string;
  alert_code: string;
  severity: "INFO" | "WARNING" | "HIGH" | "CRITICAL";
  state_label: string;
  detail: string;
  recommended_action: string;
  bypass_dedup: boolean;
  status: "ACTIVE" | "ACKNOWLEDGED" | "RESOLVED";
  acknowledged_by: string | null;
  acknowledged_at_utc: string | null;
  last_updated_utc: string | null;
}

export type HaAutomationTriggerType =
  | "ARRIVAL_CONFIRMED"
  | "BEDTIME"
  | "DEPARTURE"
  | "ROOM_TEMP_HIGH"
  | "ROOM_TEMP_LOW"
  | "SCHEDULED"
  | "MANUAL";

export interface HaAutomationRuleView {
  id: string;
  name: string;
  purpose: string;
  trigger_type: HaAutomationTriggerType;
  target_entity_id: string;
  target_room: string;
  action_domain: "climate" | "light" | "switch" | "lock" | "notification";
  action_name: string;
  action_params: Record<string, unknown>;
  conditions: Record<string, unknown>;
  enabled: boolean;
  require_parent_auth: boolean;
  cooldown_seconds: number;
  notify_on_execution: boolean;
  notify_on_failure: boolean;
  verification_method: string;
  last_executed_at_utc: string | null;
  last_outcome: string | null;
  last_error_detail: string | null;
  updated_at_utc: string;
  updated_by: string;
}

export interface HaAutomationExecutionView {
  id: string;
  rule_id: string | null;
  trigger_source: string;
  target_entity_id: string;
  action_domain: string;
  action_name: string;
  params: Record<string, unknown>;
  verification_stage: string;
  verified: boolean;
  detail: string;
  actor_id: string;
  executed_at_utc: string;
}

export interface HaWorkflowSummaryView {
  all_locks_secured: boolean;
  unlocked_locks: string[];
  open_doors: string[];
  active_lights: string[];
  active_climates: string[];
  unavailable_devices: string[];
  pending_routine_tasks: string[];
  weather_advisory: string | null;
  active_safety_alerts: number;
}

export interface HomeAssistantSensorReadingView {
  entity_id: string;
  friendly_name: string;
  room: string;
  sensor_kind: "temperature" | "humidity" | "power" | "energy" | "signal" | "other";
  value: string;
  numeric_value: number | null;
  unit_of_measurement: string | null;
  device_class: string | null;
  state_class: string | null;
  online: boolean;
  last_updated_utc: string | null;
}

export interface HomeAssistantWeatherSummaryView {
  entity_id: string;
  friendly_name: string;
  state: string;
  temperature: number | null;
  temperature_unit: string;
  humidity_pct: number | null;
  pressure: number | null;
  pressure_unit: string;
  wind_speed: number | null;
  wind_speed_unit: string;
  wind_bearing: number | null;
  uv_index: number | null;
  cloud_coverage: number | null;
  dew_point: number | null;
  attribution: string | null;
  supported_features: number;
  supports_daily_forecast: boolean;
  supports_hourly_forecast: boolean;
  daily_forecast: Array<Record<string, unknown>>;
  hourly_forecast: Array<Record<string, unknown>>;
  online: boolean;
  last_updated_utc: string | null;
}

export interface HomeAssistantRoomSummaryView {
  room: string;
  climate_ids: string[];
  switch_ids: string[];
  light_ids: string[];
  sensor_ids: string[];
  temperature_c: number | null;
  humidity_pct: number | null;
  power_kw: number | null;
  energy_kwh_today: number | null;
}

export interface HomeAssistantEnvironmentSummaryView {
  total_power_kw: number;
  total_energy_kwh_today: number;
  meross_signal_strength_pct: number | null;
  weather_state: string | null;
  weather_temperature_c: number | null;
  weather_humidity_pct: number | null;
  backup_manager_state: string | null;
}

export interface HomeAssistantDiscoveredEntityView {
  entity_id: string;
  domain: string;
  category: HaEntityCategory;
  friendly_name: string;
  state: string;
  available: boolean;
  device_class: string | null;
  unit_of_measurement: string | null;
  last_updated_utc: string | null;
}

export interface HomeAssistantNormalizedEventView {
  id: string;
  dedup_key: string;
  event_type: string;
  entity_id: string;
  domain: string;
  category: HaEntityCategory;
  friendly_name: string;
  previous_state: string | null;
  current_state: string;
  available: boolean;
  occurred_at_utc: string;
  source: "HOME_ASSISTANT_WS" | "HOME_ASSISTANT_REST";
  monitoring_only: boolean;
}

export interface HomeAssistantIntegrationSnapshotView {
  configured: boolean;
  connection_status: HaConnectionStatus;
  connected: boolean;
  ws_active: boolean;
  instance_url: string | null;
  ha_version: string | null;
  location_name: string | null;
  available_device_count: number;
  total_entity_count: number;
  discovered_entities: HomeAssistantDiscoveredEntityView[];
  relevant_sensors: HomeAssistantDiscoveredEntityView[];
  locks?: HomeAssistantLockDeviceView[];
  switches?: HomeAssistantSwitchDeviceView[];
  climates?: HomeAssistantClimateDeviceView[];
  lights?: HomeAssistantLightDeviceView[];
  sensors?: HomeAssistantSensorReadingView[];
  safety_alerts?: HomeAssistantSafetyAlertView[];
  weather?: HomeAssistantWeatherSummaryView | null;
  rooms?: HomeAssistantRoomSummaryView[];
  environment?: HomeAssistantEnvironmentSummaryView | null;
  automation_rules?: HaAutomationRuleView[];
  automation_executions?: HaAutomationExecutionView[];
  meross_entity_id?: string | null;
  allowed_switch_entity_ids?: string[];
  allowed_entity_ids?: string[];
  recent_events: HomeAssistantNormalizedEventView[];
  last_event_received: HomeAssistantNormalizedEventView | null;
  last_successful_connection_utc: string | null;
  last_sync_at_utc: string | null;
  last_error_code: string | null;
  last_error_detail: string | null;
  reconnect_attempts: number;
  lock_monitoring_only: boolean;
}

export interface HomeAssistantTestResponse {
  ok: boolean;
  connection_status: HaConnectionStatus;
  instance_url: string | null;
  api_message?: string;
  ha_version: string | null;
  location_name: string | null;
  total_entity_count: number;
  available_device_count: number;
  detail: string;
  error_code: string | null;
  snapshot: HomeAssistantIntegrationSnapshotView;
}

export type IntelRecordType =
  | "BIRTHDAY"
  | "DEADLINE"
  | "APPOINTMENT"
  | "EVENT"
  | "PAYMENT_DUE"
  | "RENEWAL"
  | "TASK"
  | "REMINDER";

export type IntelSourceType = "GMAIL" | "MANUAL" | "TASK" | "HOUSEHOLD" | "HOME_ASSISTANT";
export type IntelPriority = "LOW" | "NORMAL" | "HIGH" | "CRITICAL";
export type IntelVerificationStatus =
  | "PENDING_CONFIRMATION"
  | "CONFIRMED"
  | "REJECTED"
  | "CONVERTED";

export interface ExtractedIntelligenceItemView {
  id: string;
  dedup_fingerprint: string;
  source_type: IntelSourceType;
  source_reference: string;
  gmail_message_id: string | null;
  sender: string | null;
  sender_verified: boolean;
  title: string;
  description: string;
  record_type: IntelRecordType;
  event_category: string;
  event_date_local: string | null;
  event_time_local: string | null;
  deadline_local: string | null;
  date_uncertain: boolean;
  ambiguity_reason: string | null;
  priority: IntelPriority;
  confidence: number;
  verification_status: IntelVerificationStatus;
  converted_target_type: string | null;
  converted_target_id: string | null;
  created_at_utc: string;
  updated_at_utc: string;
  reviewed_at_utc: string | null;
  original_subject?: string | null;
  location?: string | null;
}

export interface BirthdayIntelligenceItemView {
  id: string;
  title: string;
  person_label: string;
  date_mm_dd: string;
  next_occurrence_local: string;
  days_remaining: number;
  is_today: boolean;
  is_this_week: boolean;
  is_this_month: boolean;
  recurring_annual: boolean;
  confirmed: boolean;
  source_type: IntelSourceType;
  source_reference: string;
  preparation_suggestion: string | null;
}

export interface DeadlineIntelligenceItemView {
  id: string;
  source_type: IntelSourceType;
  source_reference: string;
  record_type: IntelRecordType;
  title: string;
  description: string;
  deadline_local: string;
  event_time_local: string | null;
  days_remaining: number;
  bucket: "OVERDUE" | "DUE_TODAY" | "DUE_TOMORROW" | "DUE_THIS_WEEK" | "UPCOMING";
  priority: IntelPriority;
  verification_status: string;
  confirmed: boolean;
}

export interface TimelineIntelligenceItemView {
  id: string;
  source_type: IntelSourceType;
  source_reference: string;
  record_type: IntelRecordType;
  title: string;
  description: string;
  event_date_local: string;
  event_time_local: string | null;
  days_remaining: number;
  priority: IntelPriority;
  verification_status: string;
  confirmed: boolean;
}

export interface ConflictInsightView {
  date_local: string;
  severity: "WARN" | "HIGH";
  item_ids: string[];
  item_titles: string[];
  reason: string;
  recommendation: string;
}

export interface ReminderPreferenceView {
  account_id: string;
  deadline_lead_hours: number;
  birthday_lead_days: number;
  appointment_lead_hours: number;
  overdue_alerts_enabled: boolean;
  birthday_prep_suggestions_enabled: boolean;
  email_notifications_enabled: boolean;
  quiet_hours_start_hhmm: string;
  quiet_hours_end_hhmm: string;
  updated_at_utc: string;
}

export interface ReminderTriggerCandidateView {
  dedup_key: string;
  category: "DEADLINE" | "BIRTHDAY" | "APPOINTMENT" | "OVERDUE";
  reference_id: string;
  title: string;
  message: string;
  priority: IntelPriority;
  due_date_local: string | null;
  already_notified: boolean;
}

export interface DailyIntelligenceBriefingView {
  greeting: string;
  generated_at_utc: string;
  local_date: string;
  timezone_name: string;
  upcoming_deadlines_count: number;
  appointments_tomorrow_count: number;
  birthdays_soon_count: number;
  pending_confirmations_count: number;
  overdue_tasks_count: number;
  highlights: string[];
  priority_insight: string;
  recommendations: string[];
}

export interface UnifiedIntelligenceHubOverviewResponse {
  generated_at_utc: string;
  timezone_name: string;
  local_date: string;
  counts: {
    upcoming_birthdays: number;
    upcoming_deadlines: number;
    upcoming_appointments: number;
    overdue_tasks: number;
    pending_confirmations: number;
    conflicts: number;
    gmail_extractions: number;
  };
  briefing: DailyIntelligenceBriefingView;
  coming_up: TimelineIntelligenceItemView[];
  deadlines: DeadlineIntelligenceItemView[];
  conflicts: ConflictInsightView[];
  birthdays: BirthdayIntelligenceItemView[];
  pending_confirmations: ExtractedIntelligenceItemView[];
  gmail_extractions: ExtractedIntelligenceItemView[];
  confirmed_items: ExtractedIntelligenceItemView[];
  household_calendar?: ImportantDateItem[];
  household_context: {
    connected?: boolean;
    connection_status?: string;
    available_device_count?: number;
    relevant_sensors?: Array<{
      entity_id: string;
      friendly_name: string;
      category: string;
      state: string;
      available: boolean;
    }>;
    last_event?: {
      event_type: string;
      entity_id: string;
      current_state: string;
      occurred_at_utc: string;
    } | null;
  };
  reminder_preferences: ReminderPreferenceView | null;
  active_reminders: ReminderTriggerCandidateView[];
}

export type LifePlannerHorizonGroup =
  | "OVERDUE"
  | "TODAY"
  | "TOMORROW"
  | "THIS_WEEK"
  | "NEXT_WEEK"
  | "LATER"
  | "UNCERTAIN";

export type LifePlannerCategory =
  | "TASK"
  | "DEADLINE"
  | "BIRTHDAY"
  | "APPOINTMENT"
  | "EVENT"
  | "REMINDER"
  | "PAYMENT_DUE"
  | "RENEWAL";

export interface LifePlannerEntryView {
  id: string;
  entity_kind: "CHORE" | "IMPORTANT_DATE" | "MAINTENANCE" | "EXTRACTED";
  entity_id: string;
  title: string;
  description: string | null;
  event_date_local: string | null;
  event_time_local: string | null;
  location: string | null;
  category: LifePlannerCategory;
  sub_category: string;
  task_audience: "ADULT" | "KID" | null;
  assigned_member_name: string | null;
  days_remaining: number | null;
  horizon_group: LifePlannerHorizonGroup;
  priority: IntelPriority;
  source_type: string;
  source_reference: string;
  approval_status: string;
  completion_status: "PENDING" | "COMPLETED";
  verification_status: string;
  date_uncertain: boolean;
  ambiguity_reason: string | null;
}

export interface LifePlannerAppointmentView {
  id: string;
  title: string;
  description: string | null;
  date_local: string;
  time_local: string | null;
  location: string | null;
  source_type: string;
  source_reference: string;
  confirmation_status: string;
  days_remaining: number;
  has_conflict: boolean;
  conflict_reason: string | null;
}

export interface LifePlannerBirthdayView {
  id: string;
  title: string;
  person_label: string;
  date_mm_dd: string;
  next_occurrence_local: string;
  days_remaining: number;
  is_today: boolean;
  is_this_week: boolean;
  is_this_month: boolean;
  recurring_annual: boolean;
  confirmed: boolean;
  source_type: string;
  source_reference: string;
  reminder_status: string;
  preparation_suggestion: string | null;
}

export interface LifePlannerOverviewResponse {
  generated_at_utc: string;
  timezone_name: string;
  local_date: string;
  counts: {
    pending_tasks: number;
    upcoming_deadlines: number;
    birthdays: number;
    appointments: number;
    overdue_items: number;
    upcoming_events: number;
    kids_pending_tasks: number;
    kids_completed_tasks: number;
    parent_pending_review: number;
    completed_items: number;
  };
  timeline_groups: Record<LifePlannerHorizonGroup, LifePlannerEntryView[]>;
  timeline: LifePlannerEntryView[];
  tasks: HouseholdChore[];
  kids_tasks: HouseholdChore[];
  completed_tasks: HouseholdChore[];
  deadlines: DeadlineIntelligenceItemView[];
  deadline_conflicts: ConflictInsightView[];
  appointments: LifePlannerAppointmentView[];
  appointment_conflicts: ConflictInsightView[];
  birthdays: LifePlannerBirthdayView[];
  events: LifePlannerEntryView[];
  parent_review: ExtractedIntelligenceItemView[];
  gmail_extractions: ExtractedIntelligenceItemView[];
  active_reminders: ReminderTriggerCandidateView[];
  reminder_preferences: ReminderPreferenceView | null;
}

export interface CreatePlannerTaskPayload {
  title: string;
  description?: string;
  due_date_local?: string;
  priority?: IntelPriority;
  category?: string;
  task_audience?: "ADULT" | "KID";
  assigned_member_name?: string;
  recurrence?: ChoreRecurrencePattern;
  age_appropriate_note?: string;
}

export interface UpdatePlannerTaskPayload {
  title?: string;
  description?: string;
  due_date_local?: string;
  priority?: IntelPriority;
  category?: string;
  task_audience?: "ADULT" | "KID";
  assigned_member_name?: string;
  age_appropriate_note?: string;
}

export interface CreatePlannerDatePayload {
  title: string;
  date_mm_dd?: string;
  full_date_local?: string;
  event_time_local?: string;
  location?: string;
  description?: string;
  category: "BIRTHDAY" | "SCHOOL_HOLIDAY" | "APPOINTMENT" | "FAMILY_EVENT";
  visibility_scope?: "HOUSEHOLD_SHARED" | "PARENT_PRIVATE";
}

export interface UpdatePlannerDatePayload {
  title?: string;
  date_mm_dd?: string;
  full_date_local?: string;
  event_time_local?: string;
  location?: string;
  description?: string;
  category?: "BIRTHDAY" | "SCHOOL_HOLIDAY" | "APPOINTMENT" | "FAMILY_EVENT";
  visibility_scope?: "HOUSEHOLD_SHARED" | "PARENT_PRIVATE";
}
