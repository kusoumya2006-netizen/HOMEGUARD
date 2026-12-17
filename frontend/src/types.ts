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
  | "family"
  | "routine"
  | "operations"
  | "resources"
  | "companion"
  | "safety"
  | "activity"
  | "experience"
  | "settings"
  | "diagnostics";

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

export interface GmailStatusResponse {
  oauth_configured: boolean;
  required_scope: string;
  redirect_uri: string;
  setup_requirements: string[];
  status: GmailConnectionStatus;
  granted_scope: string | null;
  token_expires_at_utc: string | null;
  account_hint: string | null;
  last_sync_at_utc: string | null;
  last_sync_status: string | null;
  last_error_code: string | null;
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
