import { useMemo, useState } from "react";
import { formatLocalTime } from "./formatters.ts";
import type {
  CreatePlannerDatePayload,
  CreatePlannerTaskPayload,
  ExtractedIntelligenceItemView,
  GmailStatusResponse,
  HouseholdChore,
  IntelPriority,
  LifePlannerEntryView,
  LifePlannerHorizonGroup,
  LifePlannerOverviewResponse,
  ReminderPreferenceView,
  Role,
  UpdatePlannerDatePayload,
  UpdatePlannerTaskPayload,
  VerificationStatus,
} from "./types.ts";

export type LifePlannerSectionTab =
  | "timeline"
  | "todo"
  | "kids"
  | "deadlines"
  | "appointments"
  | "birthdays"
  | "events"
  | "completed"
  | "review";

export interface LifePlannerViewProps {
  role: Role;
  overview: LifePlannerOverviewResponse | null;
  gmailStatus: GmailStatusResponse | null;
  stepUpValid?: boolean;
  totpEnabled?: boolean;
  initialSection?: LifePlannerSectionTab;
  busy: boolean;
  onRefresh: () => void;
  onSyncGmail: (retrieveTrustedContent?: boolean) => void;
  onCreateTask: (payload: CreatePlannerTaskPayload) => Promise<boolean>;
  onUpdateTask: (taskId: string, payload: UpdatePlannerTaskPayload) => Promise<boolean>;
  onDeleteTask: (taskId: string) => void;
  onCompleteTask: (taskId: string, verificationStatus?: VerificationStatus) => void;
  onReopenTask: (taskId: string) => void;
  onCreateDate: (payload: CreatePlannerDatePayload) => Promise<boolean>;
  onUpdateDate: (dateId: string, payload: UpdatePlannerDatePayload) => Promise<boolean>;
  onDeleteDate: (dateId: string) => void;
  onApproveCandidate: (
    itemId: string,
    convertTo: "PLANNER" | "CALENDAR" | "TASK" | "CONFIRM_ONLY",
  ) => void;
  onRejectCandidate: (itemId: string) => void;
  onEditCandidate: (
    itemId: string,
    payload: {
      title?: string;
      event_date_local?: string;
      event_time_local?: string;
      deadline_local?: string;
      priority?: IntelPriority;
      clear_uncertainty?: boolean;
    },
  ) => Promise<boolean>;
  onSaveReminderPreferences: (payload: Partial<ReminderPreferenceView>) => Promise<boolean>;
  onEvaluateReminders: () => void;
  onStepUp?: (password: string, totpCode: string) => void;
}

const HORIZON_ORDER: Array<{ key: LifePlannerHorizonGroup; label: string }> = [
  { key: "OVERDUE", label: "Overdue" },
  { key: "TODAY", label: "Today" },
  { key: "TOMORROW", label: "Tomorrow" },
  { key: "THIS_WEEK", label: "This Week" },
  { key: "NEXT_WEEK", label: "Next Week" },
  { key: "LATER", label: "Later" },
  { key: "UNCERTAIN", label: "Needs Date Confirmation" },
];

const KID_CATEGORIES: Array<{
  value: string;
  label: string;
  themeClass: string;
  praise: string;
}> = [
  { value: "HOMEWORK", label: "Homework", themeClass: "hg-kid-card-yellow", praise: "Brain power superstar!" },
  { value: "READING", label: "Reading", themeClass: "hg-kid-card-blue", praise: "Amazing story explorer!" },
  { value: "CLEANING_ROOM", label: "Cleaning Room", themeClass: "hg-kid-card-mint", praise: "Tidy room hero!" },
  { value: "BRUSHING_TEETH", label: "Brushing Teeth", themeClass: "hg-kid-card-coral", praise: "Sparkling smile champion!" },
  { value: "EXERCISE", label: "Exercise", themeClass: "hg-kid-card-orange", praise: "Super strong mover!" },
  { value: "BEDTIME_ROUTINE", label: "Bedtime Routine", themeClass: "hg-kid-card-lavender", praise: "Cozy sleep champion!" },
  { value: "GENERAL", label: "Fun Helper", themeClass: "hg-kid-card-turquoise", praise: "Awesome household helper!" },
];

function formatCalendarHeader(isoDate: string | null): string {
  if (!isoDate || isoDate.length < 10) return "UNSCHEDULED";
  const parsed = new Date(`${isoDate.slice(0, 10)}T00:00:00`);
  if (Number.isNaN(parsed.getTime())) return isoDate;
  return parsed
    .toLocaleDateString("en-US", { month: "long", day: "numeric" })
    .toUpperCase();
}

function formatReadableCategory(category: string): string {
  return category
    .toLowerCase()
    .split("_")
    .map((p) => p.charAt(0).toUpperCase() + p.slice(1))
    .join(" ");
}

function priorityClass(priority: string): string {
  if (priority === "CRITICAL") return "hg-badge hg-badge-danger";
  if (priority === "HIGH") return "hg-badge hg-badge-warn";
  return "hg-badge";
}

function CategoryIcon({ category }: { category: string }) {
  if (category === "BIRTHDAY") {
    return (
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
        <path d="M12 3v4M8 7h8a3 3 0 0 1 3 3v9H5v-9a3 3 0 0 1 3-3z" />
        <path d="M5 14h14" />
      </svg>
    );
  }
  if (category === "DEADLINE" || category === "PAYMENT_DUE" || category === "RENEWAL") {
    return (
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
        <circle cx="12" cy="12" r="9" />
        <path d="M12 7v5l3 2" />
      </svg>
    );
  }
  if (category === "APPOINTMENT" || category === "EVENT") {
    return (
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
        <rect x="3" y="4" width="18" height="17" rx="2" />
        <path d="M16 2v4M8 2v4M3 10h18" />
      </svg>
    );
  }
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
      <path d="M9 11l3 3L20 6" />
      <path d="M20 12v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9" />
    </svg>
  );
}

function KidCategoryIllustration({ category }: { category: string }) {
  if (category === "HOMEWORK") {
    return (
      <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
        <path d="M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4 12.5-12.5z" />
      </svg>
    );
  }
  if (category === "READING") {
    return (
      <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
        <path d="M2 6a4 4 0 0 1 4-4h6v18H6a4 4 0 0 0-4 4V6zM22 6a4 4 0 0 0-4-4h-6v18h6a4 4 0 0 1 4 4V6z" />
      </svg>
    );
  }
  if (category === "CLEANING_ROOM") {
    return (
      <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
        <path d="M12 2l2.4 5.2L20 8l-4 4 1 5.8-5-2.8-5 2.8 1-5.8-4-4 5.6-.8z" />
      </svg>
    );
  }
  if (category === "BRUSHING_TEETH") {
    return (
      <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
        <circle cx="12" cy="12" r="9" />
        <path d="M8 14s1.5 2 4 2 4-2 4-2M9 9h.01M15 9h.01" />
      </svg>
    );
  }
  if (category === "EXERCISE") {
    return (
      <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
        <path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z" />
      </svg>
    );
  }
  if (category === "BEDTIME_ROUTINE") {
    return (
      <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
        <path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" />
      </svg>
    );
  }
  return (
    <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
      <circle cx="12" cy="12" r="5" />
      <path d="M12 1v2M12 21v2M4.2 4.2l1.4 1.4M18.4 18.4l1.4 1.4M1 12h2M21 12h2" />
    </svg>
  );
}

function getKidTheme(category: string | undefined) {
  return (
    KID_CATEGORIES.find((k) => k.value === (category ?? "").toUpperCase()) ?? KID_CATEGORIES[6]
  );
}

export function LifePlannerView({
  role,
  overview,
  gmailStatus,
  stepUpValid = true,
  totpEnabled = false,
  initialSection = "timeline",
  busy,
  onRefresh,
  onSyncGmail,
  onCreateTask,
  onUpdateTask,
  onDeleteTask,
  onCompleteTask,
  onReopenTask,
  onCreateDate,
  onUpdateDate,
  onDeleteDate,
  onApproveCandidate,
  onRejectCandidate,
  onEditCandidate,
  onSaveReminderPreferences,
  onEvaluateReminders,
  onStepUp,
}: LifePlannerViewProps) {
  const isAdmin = role === "ADMIN_PARENT";
  const [section, setSection] = useState<LifePlannerSectionTab>(initialSection);
  const [horizonFilter, setHorizonFilter] = useState<LifePlannerHorizonGroup | "ALL">("ALL");
  const [searchQuery, setSearchQuery] = useState("");
  const [kidSafeMode, setKidSafeMode] = useState<boolean>(!isAdmin);
  const [celebrationMsg, setCelebrationMsg] = useState<string | null>(null);

  // Quick Task Composer state
  const [showTaskForm, setShowTaskForm] = useState(false);
  const [editingTaskId, setEditingTaskId] = useState<string | null>(null);
  const [taskTitle, setTaskTitle] = useState("");
  const [taskDesc, setTaskDesc] = useState("");
  const [taskDueDate, setTaskDueDate] = useState("");
  const [taskPriority, setTaskPriority] = useState<IntelPriority>("NORMAL");
  const [taskAudience, setTaskAudience] = useState<"ADULT" | "KID">("ADULT");
  const [taskCategory, setTaskCategory] = useState("HOUSEHOLD");
  const [taskAssignee, setTaskAssignee] = useState("Parent");

  // Date / Birthday / Appointment Composer state
  const [showDateForm, setShowDateForm] = useState(false);
  const [editingDateId, setEditingDateId] = useState<string | null>(null);
  const [dateTitle, setDateTitle] = useState("");
  const [dateCategory, setDateCategory] = useState<
    "BIRTHDAY" | "APPOINTMENT" | "FAMILY_EVENT" | "SCHOOL_HOLIDAY"
  >("BIRTHDAY");
  const [dateFullIso, setDateFullIso] = useState("");
  const [dateMmDd, setDateMmDd] = useState("");
  const [dateTime, setDateTime] = useState("");
  const [dateLocation, setDateLocation] = useState("");
  const [dateDescription, setDateDescription] = useState("");

  // Parent Review inline edit & step-up state
  const [editingCand, setEditingCand] = useState<ExtractedIntelligenceItemView | null>(null);
  const [candTitle, setCandTitle] = useState("");
  const [candDate, setCandDate] = useState("");
  const [candTime, setCandTime] = useState("");
  const [candPriority, setCandPriority] = useState<IntelPriority>("NORMAL");
  const [stepUpPassword, setStepUpPassword] = useState("");
  const [stepUpTotp, setStepUpTotp] = useState("");

  // Reminder preference sliders
  const prefs = overview?.reminder_preferences;
  const [deadlineHours, setDeadlineHours] = useState<number>(prefs?.deadline_lead_hours ?? 24);
  const [birthdayDays, setBirthdayDays] = useState<number>(prefs?.birthday_lead_days ?? 7);
  const [apptHours, setApptHours] = useState<number>(prefs?.appointment_lead_hours ?? 12);

  const q = searchQuery.trim().toLowerCase();
  const counts = overview?.counts ?? {
    pending_tasks: 0,
    upcoming_deadlines: 0,
    birthdays: 0,
    appointments: 0,
    overdue_items: 0,
    upcoming_events: 0,
    kids_pending_tasks: 0,
    kids_completed_tasks: 0,
    parent_pending_review: 0,
    completed_items: 0,
  };

  const startCreateTask = (audience: "ADULT" | "KID") => {
    setEditingTaskId(null);
    setTaskTitle("");
    setTaskDesc("");
    setTaskDueDate(overview?.local_date ?? "");
    setTaskPriority("NORMAL");
    setTaskAudience(audience);
    setTaskCategory(audience === "KID" ? "HOMEWORK" : "HOUSEHOLD");
    setTaskAssignee(audience === "KID" ? "Child" : "Parent");
    setShowTaskForm(true);
  };

  const startEditTask = (chore: HouseholdChore) => {
    setEditingTaskId(chore.id);
    setTaskTitle(chore.title);
    setTaskDesc(chore.description ?? chore.age_appropriate_note ?? "");
    setTaskDueDate(chore.due_date_local ?? chore.occurrence_date_local ?? "");
    setTaskPriority(chore.priority ?? "NORMAL");
    const aud = chore.task_audience ?? "ADULT";
    setTaskAudience(aud);
    setTaskCategory(chore.category ?? (aud === "KID" ? "HOMEWORK" : "HOUSEHOLD"));
    setTaskAssignee(chore.assigned_member_name);
    setShowTaskForm(true);
  };

  const filteredTimelineGroups = useMemo(() => {
    const groups = overview?.timeline_groups;
    if (!groups) return [];
    const targetGroups =
      horizonFilter === "ALL"
        ? HORIZON_ORDER
        : HORIZON_ORDER.filter((h) => h.key === horizonFilter);

    return targetGroups
      .map((grp) => {
        const raw = (groups[grp.key] ?? []).filter((item) => {
          if (!q) return true;
          return (
            item.title.toLowerCase().includes(q) ||
            (item.description ?? "").toLowerCase().includes(q) ||
            item.category.toLowerCase().includes(q) ||
            item.source_type.toLowerCase().includes(q)
          );
        });
        const byDate: Array<{ dateKey: string; dateLabel: string; entries: LifePlannerEntryView[] }> = [];
        for (const entry of raw) {
          const dk = entry.event_date_local ?? "UNDATED";
          const last = byDate[byDate.length - 1];
          if (last && last.dateKey === dk) {
            last.entries.push(entry);
          } else {
            byDate.push({
              dateKey: dk,
              dateLabel: formatCalendarHeader(entry.event_date_local),
              entries: [entry],
            });
          }
        }
        return { key: grp.key, label: grp.label, items: raw, byDate };
      })
      .filter((g) => g.items.length > 0);
  }, [overview, horizonFilter, q]);

  const pendingTodos = useMemo(
    () =>
      (overview?.tasks ?? []).filter((t) => {
        if (t.status === "COMPLETED") return false;
        if (!q) return true;
        return (
          t.title.toLowerCase().includes(q) ||
          (t.description ?? "").toLowerCase().includes(q) ||
          t.assigned_member_name.toLowerCase().includes(q)
        );
      }),
    [overview, q],
  );

  const kidsTasksFiltered = useMemo(
    () =>
      (overview?.kids_tasks ?? []).filter((t) => {
        if (!q) return true;
        return t.title.toLowerCase().includes(q) || (t.category ?? "").toLowerCase().includes(q);
      }),
    [overview, q],
  );

  const kidsCompletedCount = kidsTasksFiltered.filter((t) => t.status === "COMPLETED").length;
  const kidsTotalCount = kidsTasksFiltered.length;
  const kidsProgressPct = kidsTotalCount > 0 ? Math.round((kidsCompletedCount / kidsTotalCount) * 100) : 0;

  return (
    <div className="hg-stack hg-planner-shell">
      {/* YOUR UPCOMING Hero & Summary Cards */}
      <section className="hg-card hg-planner-hero" aria-label="HOMEGUARD Life Planner Overview">
        <div className="hg-card-header">
          <div>
            <p className="hg-eyebrow">
              HOMEGUARD LIFE PLANNER · AI-POWERED HOUSEHOLD &amp; PERSONAL PLANNER
            </p>
            <h2 className="hg-planner-title">YOUR UPCOMING</h2>
            <p className="hg-muted" style={{ marginTop: "0.2rem" }}>
              Everything important, organised in one place. ({overview?.timezone_name ?? "Local"} ·{" "}
              {overview?.local_date ?? "—"})
            </p>
          </div>
          <div className="hg-row-actions" style={{ flexWrap: "wrap" }}>
            <input
              type="search"
              className="hg-input hg-planner-search"
              aria-label="Search Life Planner"
              placeholder="Search tasks, deadlines, birthdays..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
            />
            <button type="button" className="hg-btn hg-btn-sm" disabled={busy} onClick={onRefresh}>
              Refresh Planner
            </button>
            {isAdmin ? (
              <button
                type="button"
                className="hg-btn hg-btn-sm"
                disabled={busy || gmailStatus?.status !== "CONNECTED"}
                onClick={() => onSyncGmail(true)}
              >
                Sync Authorized Gmail
              </button>
            ) : null}
            <button
              type="button"
              className="hg-btn hg-btn-primary hg-btn-sm"
              disabled={busy}
              onClick={() => startCreateTask(section === "kids" ? "KID" : "ADULT")}
            >
              + New Task
            </button>
          </div>
        </div>

        {/* 6 Clickable Summary Filter Cards */}
        <div className="hg-planner-summary-grid" role="group" aria-label="Upcoming summary filters">
          <button
            type="button"
            className={`hg-planner-stat-card ${section === "todo" ? "is-active" : ""}`}
            onClick={() => {
              setSection("todo");
              setHorizonFilter("ALL");
            }}
          >
            <span className="hg-small">Pending Tasks</span>
            <strong className="hg-kpi-val">{counts.pending_tasks}</strong>
          </button>
          <button
            type="button"
            className={`hg-planner-stat-card ${section === "deadlines" ? "is-active" : ""}`}
            onClick={() => setSection("deadlines")}
          >
            <span className="hg-small">Upcoming Deadlines</span>
            <strong className="hg-kpi-val">{counts.upcoming_deadlines}</strong>
          </button>
          <button
            type="button"
            className={`hg-planner-stat-card ${section === "birthdays" ? "is-active" : ""}`}
            onClick={() => setSection("birthdays")}
          >
            <span className="hg-small">Birthdays</span>
            <strong className="hg-kpi-val">{counts.birthdays}</strong>
          </button>
          <button
            type="button"
            className={`hg-planner-stat-card ${section === "appointments" ? "is-active" : ""}`}
            onClick={() => setSection("appointments")}
          >
            <span className="hg-small">Appointments</span>
            <strong className="hg-kpi-val">{counts.appointments}</strong>
          </button>
          <button
            type="button"
            className={`hg-planner-stat-card ${
              section === "timeline" && horizonFilter === "OVERDUE" ? "is-active" : ""
            }`}
            onClick={() => {
              setSection("timeline");
              setHorizonFilter("OVERDUE");
            }}
          >
            <span className="hg-small">Overdue Items</span>
            <strong
              className="hg-kpi-val"
              style={counts.overdue_items > 0 ? { color: "var(--hg-crimson)" } : undefined}
            >
              {counts.overdue_items}
            </strong>
          </button>
          <button
            type="button"
            className={`hg-planner-stat-card ${section === "events" ? "is-active" : ""}`}
            onClick={() => setSection("events")}
          >
            <span className="hg-small">Upcoming Events</span>
            <strong className="hg-kpi-val">{counts.upcoming_events}</strong>
          </button>
        </div>

        {/* Life Planner Internal Section Tabs */}
        <div className="hg-planner-tabs" role="tablist" aria-label="Life Planner sections">
          {(
            [
              ["timeline", "Date-Wise Timeline"],
              ["todo", `My To-Do (${counts.pending_tasks})`],
              ["kids", `Kids Tasks (${counts.kids_pending_tasks})`],
              ["deadlines", `Deadlines (${counts.upcoming_deadlines})`],
              ["appointments", `Appointments (${counts.appointments})`],
              ["birthdays", `Birthdays (${counts.birthdays})`],
              ["events", `Upcoming Events (${counts.upcoming_events})`],
              ["completed", `Completed (${counts.completed_items})`],
              ...(isAdmin
                ? ([["review", `Gmail & Parent Review (${counts.parent_pending_review})`]] as Array<
                    [LifePlannerSectionTab, string]
                  >)
                : []),
            ] as Array<[LifePlannerSectionTab, string]>
          ).map(([tabKey, label]) => (
            <button
              key={tabKey}
              type="button"
              role="tab"
              aria-selected={section === tabKey}
              className={`hg-btn hg-btn-sm ${
                section === tabKey
                  ? tabKey === "kids"
                    ? "hg-btn-kid-tab-active"
                    : "hg-btn-primary"
                  : ""
              }`}
              onClick={() => {
                setSection(tabKey);
                if (tabKey === "timeline") setHorizonFilter("ALL");
              }}
            >
              {label}
            </button>
          ))}
        </div>
      </section>

      {/* Inline Add / Edit Task Form */}
      {showTaskForm && (!kidSafeMode || isAdmin) ? (
        <section className="hg-card" aria-label="Task editor">
          <div className="hg-card-header">
            <h3 className="hg-card-title">{editingTaskId ? "Edit Task" : "Add Planner Task"}</h3>
            <button type="button" className="hg-btn hg-btn-sm" onClick={() => setShowTaskForm(false)}>
              Close
            </button>
          </div>
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              if (!taskTitle.trim()) return;
              const ok = editingTaskId
                ? await onUpdateTask(editingTaskId, {
                    title: taskTitle.trim(),
                    description: taskDesc.trim(),
                    due_date_local: taskDueDate.trim(),
                    priority: taskPriority,
                    category: taskCategory,
                    task_audience: taskAudience,
                    assigned_member_name: taskAssignee.trim() || "Parent",
                  })
                : await onCreateTask({
                    title: taskTitle.trim(),
                    description: taskDesc.trim() || undefined,
                    due_date_local: taskDueDate.trim() || undefined,
                    priority: taskPriority,
                    category: taskCategory,
                    task_audience: taskAudience,
                    assigned_member_name: taskAssignee.trim() || "Parent",
                  });
              if (ok) {
                setShowTaskForm(false);
                setEditingTaskId(null);
              }
            }}
          >
            <div className="hg-form-grid">
              <label className="hg-field">
                <span>Task title</span>
                <input
                  className="hg-input"
                  aria-label="Task title"
                  placeholder="e.g. Submit science permission form"
                  value={taskTitle}
                  onChange={(e) => setTaskTitle(e.target.value)}
                  required
                />
              </label>
              <label className="hg-field">
                <span>Due date</span>
                <input
                  className="hg-input"
                  type="date"
                  aria-label="Task due date"
                  value={taskDueDate}
                  onChange={(e) => setTaskDueDate(e.target.value)}
                />
              </label>
              <label className="hg-field">
                <span>Priority</span>
                <select
                  className="hg-input"
                  aria-label="Task priority"
                  value={taskPriority}
                  onChange={(e) => setTaskPriority(e.target.value as IntelPriority)}
                >
                  <option value="LOW">Low</option>
                  <option value="NORMAL">Normal</option>
                  <option value="HIGH">High</option>
                  <option value="CRITICAL">Critical</option>
                </select>
              </label>
              <label className="hg-field">
                <span>Space</span>
                <select
                  className="hg-input"
                  aria-label="Task space"
                  value={taskAudience}
                  onChange={(e) => {
                    const nextAud = e.target.value as "ADULT" | "KID";
                    setTaskAudience(nextAud);
                    if (nextAud === "KID") {
                      setTaskCategory("HOMEWORK");
                      if (taskAssignee === "Parent") setTaskAssignee("Child");
                    } else {
                      setTaskCategory("HOUSEHOLD");
                      if (taskAssignee === "Child") setTaskAssignee("Parent");
                    }
                  }}
                >
                  <option value="ADULT">Parent / Household To-Do</option>
                  <option value="KID">Kids Tasks (Ages 6–10)</option>
                </select>
              </label>
              <label className="hg-field">
                <span>Category</span>
                <select
                  className="hg-input"
                  aria-label="Task category"
                  value={taskCategory}
                  onChange={(e) => setTaskCategory(e.target.value)}
                >
                  {taskAudience === "KID" ? (
                    KID_CATEGORIES.map((kc) => (
                      <option key={kc.value} value={kc.value}>
                        {kc.label}
                      </option>
                    ))
                  ) : (
                    <>
                      <option value="HOUSEHOLD">Household</option>
                      <option value="WORK">Work</option>
                      <option value="ERRAND">Errand</option>
                      <option value="DEADLINE">Deadline Task</option>
                      <option value="FINANCE">Finance / Bills</option>
                    </>
                  )}
                </select>
              </label>
              <label className="hg-field">
                <span>Assigned to</span>
                <input
                  className="hg-input"
                  aria-label="Assigned person"
                  value={taskAssignee}
                  onChange={(e) => setTaskAssignee(e.target.value)}
                />
              </label>
            </div>
            <label className="hg-field" style={{ marginTop: "0.65rem" }}>
              <span>Description (optional)</span>
              <input
                className="hg-input"
                aria-label="Task description"
                placeholder="Notes or helpful details..."
                value={taskDesc}
                onChange={(e) => setTaskDesc(e.target.value)}
              />
            </label>
            <div className="hg-row-actions" style={{ marginTop: "0.75rem" }}>
              <button type="submit" className="hg-btn hg-btn-primary hg-btn-sm" disabled={busy}>
                {editingTaskId ? "Save Task Changes" : "Save Task"}
              </button>
            </div>
          </form>
        </section>
      ) : null}

      {/* 1. UNIFIED DATE-WISE TO-DO TIMELINE */}
      {section === "timeline" ? (
        <section className="hg-card" aria-label="Unified Date-Wise To-Do Timeline">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Unified Chronological Schedule</p>
              <h3 className="hg-card-title">Date-Wise To-Do Timeline</h3>
            </div>
            <div className="hg-row-actions" style={{ flexWrap: "wrap" }}>
              <button
                type="button"
                className={`hg-btn hg-btn-sm ${horizonFilter === "ALL" ? "hg-btn-primary" : ""}`}
                onClick={() => setHorizonFilter("ALL")}
              >
                All Upcoming
              </button>
              {HORIZON_ORDER.slice(0, 6).map((h) => (
                <button
                  key={h.key}
                  type="button"
                  className={`hg-btn hg-btn-sm ${horizonFilter === h.key ? "hg-btn-primary" : ""}`}
                  onClick={() => setHorizonFilter(h.key)}
                >
                  {h.label}
                </button>
              ))}
            </div>
          </div>

          {filteredTimelineGroups.length === 0 ? (
            <div className="hg-exp-detail-box">
              <strong>Your upcoming schedule is clear.</strong>
              <p className="hg-small" style={{ marginTop: "0.25rem" }}>
                Add a task, birthday, appointment, or sync authorised Gmail messages to populate your
                chronological planner.
              </p>
            </div>
          ) : (
            <div className="hg-planner-horizon-stack">
              {filteredTimelineGroups.map((group) => (
                <div key={group.key} className="hg-planner-horizon-group">
                  <div className="hg-planner-horizon-banner">
                    <span>{group.label}</span>
                    <span className="hg-badge">{group.items.length}</span>
                  </div>
                  {group.byDate.map((dateBucket) => (
                    <div key={`${group.key}-${dateBucket.dateKey}`} className="hg-planner-date-block">
                      <h4 className="hg-planner-date-heading">
                        {dateBucket.dateLabel}
                        {dateBucket.dateKey !== "UNDATED" ? (
                          <span className="hg-small" style={{ fontWeight: 400, marginLeft: "0.5rem" }}>
                            ({dateBucket.dateKey})
                          </span>
                        ) : null}
                      </h4>
                      <ul className="hg-clean-list">
                        {dateBucket.entries.map((entry) => (
                          <li key={entry.id} className="hg-planner-item-card">
                            <div className="hg-planner-item-left">
                              <span className="hg-planner-cat-icon">
                                <CategoryIcon category={entry.category} />
                              </span>
                              <div>
                                <div className="hg-planner-item-title-row">
                                  <strong>{entry.title}</strong>
                                  <span className="hg-badge">
                                    {formatReadableCategory(entry.category)}
                                  </span>
                                  <span className={priorityClass(entry.priority)}>
                                    {entry.priority}
                                  </span>
                                  <span className="hg-badge">{entry.source_type}</span>
                                </div>
                                {entry.description ? (
                                  <p className="hg-small" style={{ margin: "0.2rem 0 0" }}>
                                    {entry.description}
                                  </p>
                                ) : null}
                                <div className="hg-small" style={{ marginTop: "0.2rem" }}>
                                  {entry.event_time_local ? `Time ${entry.event_time_local} · ` : ""}
                                  {entry.location ? `Location: ${entry.location} · ` : ""}
                                  Approval: {entry.approval_status} · Status: {entry.completion_status}
                                  {entry.date_uncertain && entry.ambiguity_reason
                                    ? ` · Review: ${entry.ambiguity_reason}`
                                    : ""}
                                </div>
                              </div>
                            </div>
                            {entry.entity_kind === "CHORE" && entry.completion_status === "PENDING" ? (
                              <button
                                type="button"
                                className="hg-btn hg-btn-ok hg-btn-sm"
                                disabled={busy}
                                onClick={() =>
                                  onCompleteTask(
                                    entry.entity_id,
                                    isAdmin ? "PARENT_VERIFIED" : "CHILD_REPORTED",
                                  )
                                }
                              >
                                Complete
                              </button>
                            ) : null}
                          </li>
                        ))}
                      </ul>
                    </div>
                  ))}
                </div>
              ))}
            </div>
          )}
        </section>
      ) : null}

      {/* 2. MY TO-DO (Interactive Adult/Household Task Manager) */}
      {section === "todo" ? (
        <section className="hg-card" aria-label="My To-Do">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Interactive Task Management</p>
              <h3 className="hg-card-title">My To-Do ({pendingTodos.length} active)</h3>
            </div>
            <button
              type="button"
              className="hg-btn hg-btn-primary hg-btn-sm"
              disabled={busy}
              onClick={() => startCreateTask("ADULT")}
            >
              + Add To-Do
            </button>
          </div>
          {pendingTodos.length === 0 ? (
            <p className="hg-small">All tasks are complete! Click + Add To-Do to create one.</p>
          ) : (
            <div className="hg-task-stack">
              {pendingTodos.map((chore) => (
                <article key={chore.id} className="hg-planner-item-card">
                  <div>
                    <div className="hg-planner-item-title-row">
                      <strong>{chore.title}</strong>
                      <span className="hg-badge">{formatReadableCategory(chore.category ?? "HOUSEHOLD")}</span>
                      <span className={priorityClass(chore.priority ?? "NORMAL")}>
                        {chore.priority ?? "NORMAL"}
                      </span>
                      <span className="hg-badge">{chore.source_type ?? "MANUAL"}</span>
                    </div>
                    {chore.description ? (
                      <p className="hg-small" style={{ margin: "0.2rem 0 0" }}>
                        {chore.description}
                      </p>
                    ) : null}
                    <div className="hg-small" style={{ marginTop: "0.2rem" }}>
                      Assigned: {chore.assigned_member_name} · Due:{" "}
                      {chore.due_date_local ?? chore.occurrence_date_local ?? "Unscheduled"}
                      {chore.source_reference ? ` · Ref: ${chore.source_reference}` : ""}
                    </div>
                  </div>
                  <div className="hg-row-actions">
                    <button
                      type="button"
                      className="hg-btn hg-btn-ok hg-btn-sm"
                      disabled={busy}
                      onClick={() =>
                        onCompleteTask(chore.id, isAdmin ? "PARENT_VERIFIED" : "CHILD_REPORTED")
                      }
                    >
                      Mark Complete
                    </button>
                    <button
                      type="button"
                      className="hg-btn hg-btn-sm"
                      disabled={busy}
                      onClick={() => startEditTask(chore)}
                    >
                      Edit
                    </button>
                    {isAdmin ? (
                      <button
                        type="button"
                        className="hg-btn hg-btn-danger-outline hg-btn-sm"
                        disabled={busy}
                        onClick={() => onDeleteTask(chore.id)}
                      >
                        Delete
                      </button>
                    ) : null}
                  </div>
                </article>
              ))}
            </div>
          )}
        </section>
      ) : null}

      {/* 3. KIDS TASKS — Dedicated Bright, Playful & Safe Child Experience */}
      {section === "kids" ? (
        <section className="hg-kids-zone" aria-label="Kids Tasks Colourful Space">
          <div className="hg-kids-header">
            <div>
              <p className="hg-kids-eyebrow">KIDS MISSION BOARD · AGES 6–10</p>
              <h3 className="hg-kids-title">My Fun Tasks Today</h3>
              <p className="hg-kids-subtitle">
                Tap a big checkbox when you finish a mission! A parent checks it to award your Gold
                Star.
              </p>
            </div>
            <div className="hg-row-actions" style={{ flexWrap: "wrap" }}>
              {isAdmin ? (
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  onClick={() => setKidSafeMode((prev) => !prev)}
                >
                  {kidSafeMode ? "Exit Kid Lock (Parent)" : "Enable Kid Lock"}
                </button>
              ) : null}
              {isAdmin && !kidSafeMode ? (
                <button
                  type="button"
                  className="hg-btn hg-btn-primary hg-btn-sm"
                  disabled={busy}
                  onClick={() => startCreateTask("KID")}
                >
                  + Add Kid Task
                </button>
              ) : null}
            </div>
          </div>

          {/* Progress Tracker */}
          <div className="hg-kids-progress-box">
            <div className="hg-kids-progress-top">
              <strong>
                Progress: {kidsCompletedCount} of {kidsTotalCount} missions checked!
              </strong>
              <span>{kidsProgressPct}%</span>
            </div>
            <div className="hg-kids-progress-track" aria-hidden="true">
              <div className="hg-kids-progress-fill" style={{ width: `${kidsProgressPct}%` }} />
            </div>
          </div>

          {celebrationMsg ? (
            <div className="hg-kid-celebration" role="status">
              <strong>★ {celebrationMsg}</strong>
            </div>
          ) : null}

          {kidsTasksFiltered.length === 0 ? (
            <div className="hg-kid-empty">
              <strong>No kids missions added yet!</strong>
              <p className="hg-small">
                Parents can add Homework, Reading, Cleaning Room, Brushing Teeth, Exercise, or
                Bedtime tasks.
              </p>
            </div>
          ) : (
            <div className="hg-kids-grid">
              {kidsTasksFiltered.map((chore) => {
                const theme = getKidTheme(chore.category);
                const done = chore.status === "COMPLETED";
                const parentVerified = chore.verification_status === "PARENT_VERIFIED";
                return (
                  <article
                    key={chore.id}
                    className={`hg-kid-card ${theme.themeClass} ${done ? "is-done" : ""}`}
                  >
                    <div className="hg-kid-card-top">
                      <span className="hg-kid-icon-bubble">
                        <KidCategoryIllustration category={(chore.category ?? "").toUpperCase()} />
                      </span>
                      <div style={{ flex: 1 }}>
                        <span className="hg-kid-cat-pill">{theme.label}</span>
                        <h4 className="hg-kid-card-title">{chore.title}</h4>
                        {chore.description || chore.age_appropriate_note ? (
                          <p className="hg-kid-card-desc">
                            {chore.description ?? chore.age_appropriate_note}
                          </p>
                        ) : null}
                      </div>
                      <button
                        type="button"
                        className={`hg-kid-checkbox ${done ? "is-checked" : ""}`}
                        aria-label={
                          done ? `${chore.title} checked` : `Mark ${chore.title} done`
                        }
                        disabled={busy || done}
                        onClick={() => {
                          onCompleteTask(chore.id, "CHILD_REPORTED");
                          setCelebrationMsg(`Way to go on "${chore.title}"! ${theme.praise}`);
                        }}
                      >
                        {done ? "✓" : ""}
                      </button>
                    </div>

                    <div className="hg-kid-card-footer">
                      <span className="hg-kid-status-text">
                        {!done
                          ? "Ready to do!"
                          : parentVerified
                            ? "Gold Star · Parent Verified!"
                            : "Awesome! Waiting for Parent check"}
                      </span>
                      {isAdmin && !kidSafeMode ? (
                        <div className="hg-row-actions">
                          {done && !parentVerified ? (
                            <button
                              type="button"
                              className="hg-btn hg-btn-ok hg-btn-sm"
                              disabled={busy}
                              onClick={() => onCompleteTask(chore.id, "PARENT_VERIFIED")}
                            >
                              Parent Verify
                            </button>
                          ) : null}
                          {done ? (
                            <button
                              type="button"
                              className="hg-btn hg-btn-sm"
                              disabled={busy}
                              onClick={() => onReopenTask(chore.id)}
                            >
                              Reopen
                            </button>
                          ) : (
                            <button
                              type="button"
                              className="hg-btn hg-btn-sm"
                              disabled={busy}
                              onClick={() => startEditTask(chore)}
                            >
                              Edit
                            </button>
                          )}
                          <button
                            type="button"
                            className="hg-btn hg-btn-danger-outline hg-btn-sm"
                            disabled={busy}
                            onClick={() => onDeleteTask(chore.id)}
                          >
                            Delete
                          </button>
                        </div>
                      ) : null}
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </section>
      ) : null}

      {/* 4. DEADLINES */}
      {section === "deadlines" ? (
        <section className="hg-card" aria-label="Deadline Tracking">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Due Dates &amp; Obligations</p>
              <h3 className="hg-card-title">Deadlines</h3>
            </div>
          </div>
          {(overview?.deadline_conflicts ?? []).length > 0 ? (
            <div className="hg-alert-banner hg-alert-banner-warn" style={{ marginBottom: "0.75rem" }}>
              <div>
                <strong>Same-Day Deadline Conflicts ({overview?.deadline_conflicts.length}):</strong>
                {(overview?.deadline_conflicts ?? []).map((c) => (
                  <div key={c.date_local} className="hg-small">
                    • {c.recommendation}
                  </div>
                ))}
              </div>
            </div>
          ) : null}
          {(overview?.deadlines ?? []).length === 0 ? (
            <p className="hg-small">No deadlines currently tracked.</p>
          ) : (
            (["OVERDUE", "DUE_TODAY", "DUE_TOMORROW", "DUE_THIS_WEEK", "UPCOMING"] as const).map(
              (bucket) => {
                const items = (overview?.deadlines ?? []).filter((d) => d.bucket === bucket);
                if (items.length === 0) return null;
                return (
                  <div key={bucket} style={{ marginBottom: "1rem" }}>
                    <h4 className="hg-planner-date-heading">{formatReadableCategory(bucket)}</h4>
                    <ul className="hg-clean-list">
                      {items.map((dl) => (
                        <li key={dl.id} className="hg-planner-item-card">
                          <div>
                            <strong>{dl.title}</strong>{" "}
                            <span className={priorityClass(dl.priority)}>{dl.priority}</span>{" "}
                            <span className="hg-badge">{dl.source_type}</span>
                            <div className="hg-small">
                              Due {dl.deadline_local}
                              {dl.event_time_local ? ` at ${dl.event_time_local}` : ""} ·{" "}
                              {dl.confirmed ? "Confirmed" : "Pending Confirmation"}
                            </div>
                          </div>
                        </li>
                      ))}
                    </ul>
                  </div>
                );
              },
            )
          )}
        </section>
      ) : null}

      {/* 5. APPOINTMENTS */}
      {section === "appointments" ? (
        <section className="hg-card" aria-label="Appointments Tracking">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Scheduled Visits &amp; Meetings</p>
              <h3 className="hg-card-title">Appointments ({overview?.appointments.length ?? 0})</h3>
            </div>
            {isAdmin ? (
              <button
                type="button"
                className="hg-btn hg-btn-primary hg-btn-sm"
                disabled={busy}
                onClick={() => {
                  setEditingDateId(null);
                  setDateCategory("APPOINTMENT");
                  setDateTitle("");
                  setDateFullIso(overview?.local_date ?? "");
                  setDateMmDd("");
                  setDateTime("10:00");
                  setDateLocation("");
                  setDateDescription("");
                  setShowDateForm(true);
                }}
              >
                + Add Appointment
              </button>
            ) : null}
          </div>
          {(overview?.appointment_conflicts ?? []).length > 0 ? (
            <div className="hg-alert-banner hg-alert-banner-warn" style={{ marginBottom: "0.75rem" }}>
              <div>
                <strong>Appointment Overlaps Detected:</strong>
                {(overview?.appointment_conflicts ?? []).map((c) => (
                  <div key={c.date_local} className="hg-small">
                    • {c.recommendation}
                  </div>
                ))}
              </div>
            </div>
          ) : null}
          {(overview?.appointments ?? []).length === 0 ? (
            <p className="hg-small">No scheduled appointments yet.</p>
          ) : (
            <ul className="hg-clean-list">
              {(overview?.appointments ?? []).map((a) => (
                <li key={a.id} className="hg-planner-item-card">
                  <div>
                    <div className="hg-planner-item-title-row">
                      <strong>{a.title}</strong>
                      <span className="hg-badge">{a.source_type}</span>
                      <span className="hg-badge hg-badge-ok">{a.confirmation_status}</span>
                      {a.has_conflict ? (
                        <span className="hg-badge hg-badge-warn">Conflict</span>
                      ) : null}
                    </div>
                    <div className="hg-small" style={{ marginTop: "0.2rem" }}>
                      {a.date_local}
                      {a.time_local ? ` at ${a.time_local}` : ""}
                      {a.location ? ` · Location: ${a.location}` : ""}
                      {a.conflict_reason ? ` · ${a.conflict_reason}` : ""}
                    </div>
                  </div>
                  {isAdmin && a.id.startsWith("date-") ? (
                    <button
                      type="button"
                      className="hg-btn hg-btn-danger-outline hg-btn-sm"
                      disabled={busy}
                      onClick={() => onDeleteDate(a.id)}
                    >
                      Remove
                    </button>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
        </section>
      ) : null}

      {/* 6. BIRTHDAYS + ADD/EDIT/REMOVE + REMINDERS */}
      {section === "birthdays" ? (
        <section className="hg-card" aria-label="Birthday Intelligence">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Annual Recurrence &amp; Leap-Day Safe</p>
              <h3 className="hg-card-title">Birthdays ({overview?.birthdays.length ?? 0})</h3>
            </div>
            {isAdmin ? (
              <button
                type="button"
                className="hg-btn hg-btn-primary hg-btn-sm"
                disabled={busy}
                onClick={() => {
                  setEditingDateId(null);
                  setDateCategory("BIRTHDAY");
                  setDateTitle("");
                  setDateFullIso("");
                  setDateMmDd("");
                  setDateTime("");
                  setDateLocation("");
                  setDateDescription("");
                  setShowDateForm(true);
                }}
              >
                + Add Birthday
              </button>
            ) : null}
          </div>

          {(overview?.birthdays ?? []).length === 0 ? (
            <p className="hg-small">No birthdays recorded yet.</p>
          ) : (
            <ul className="hg-clean-list">
              {(overview?.birthdays ?? []).map((b) => (
                <li key={b.id} className="hg-planner-item-card">
                  <div>
                    <div className="hg-planner-item-title-row">
                      <strong>{b.person_label}</strong>
                      <span className={`hg-badge ${b.confirmed ? "hg-badge-ok" : "hg-badge-warn"}`}>
                        {b.confirmed ? "Confirmed" : "Pending Confirmation"}
                      </span>
                      <span className="hg-badge">Annual Recurrence</span>
                      <span className="hg-badge">{b.reminder_status}</span>
                    </div>
                    <div className="hg-small" style={{ marginTop: "0.2rem" }}>
                      Birthday: {b.date_mm_dd} · Next occurrence: {b.next_occurrence_local} (
                      {b.days_remaining}d remaining) · Source: {b.source_type}
                    </div>
                    {b.preparation_suggestion ? (
                      <div className="hg-small" style={{ color: "var(--hg-terracotta)" }}>
                        {b.preparation_suggestion}
                      </div>
                    ) : null}
                  </div>
                  {isAdmin && b.confirmed ? (
                    <div className="hg-row-actions">
                      <button
                        type="button"
                        className="hg-btn hg-btn-sm"
                        disabled={busy}
                        onClick={() => {
                          setEditingDateId(b.id);
                          setDateCategory("BIRTHDAY");
                          setDateTitle(b.title);
                          setDateMmDd(b.date_mm_dd);
                          setDateFullIso("");
                          setDateTime("");
                          setDateLocation("");
                          setDateDescription("");
                          setShowDateForm(true);
                        }}
                      >
                        Edit
                      </button>
                      <button
                        type="button"
                        className="hg-btn hg-btn-danger-outline hg-btn-sm"
                        disabled={busy}
                        onClick={() => onDeleteDate(b.id)}
                      >
                        Remove
                      </button>
                    </div>
                  ) : null}
                </li>
              ))}
            </ul>
          )}

          {isAdmin ? (
            <form
              className="hg-exp-detail-box"
              style={{ marginTop: "1rem" }}
              onSubmit={async (e) => {
                e.preventDefault();
                await onSaveReminderPreferences({
                  deadline_lead_hours: deadlineHours,
                  birthday_lead_days: birthdayDays,
                  appointment_lead_hours: apptHours,
                });
              }}
            >
              <strong>Reminder Timing Preferences</strong>
              <div className="hg-form-grid" style={{ marginTop: "0.5rem" }}>
                <label className="hg-field">
                  <span>Birthday lead (days)</span>
                  <input
                    className="hg-input"
                    type="number"
                    min={1}
                    max={60}
                    value={birthdayDays}
                    onChange={(e) => setBirthdayDays(Number(e.target.value))}
                  />
                </label>
                <label className="hg-field">
                  <span>Deadline lead (hours)</span>
                  <input
                    className="hg-input"
                    type="number"
                    min={1}
                    max={336}
                    value={deadlineHours}
                    onChange={(e) => setDeadlineHours(Number(e.target.value))}
                  />
                </label>
                <label className="hg-field">
                  <span>Appointment lead (hours)</span>
                  <input
                    className="hg-input"
                    type="number"
                    min={1}
                    max={168}
                    value={apptHours}
                    onChange={(e) => setApptHours(Number(e.target.value))}
                  />
                </label>
              </div>
              <div className="hg-row-actions" style={{ marginTop: "0.6rem" }}>
                <button type="submit" className="hg-btn hg-btn-sm" disabled={busy}>
                  Save Reminder Timing
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  disabled={busy}
                  onClick={onEvaluateReminders}
                >
                  Dispatch Due Reminders
                </button>
                {prefs?.updated_at_utc ? (
                  <span className="hg-small">Updated {formatLocalTime(prefs.updated_at_utc)}</span>
                ) : null}
              </div>
            </form>
          ) : null}
        </section>
      ) : null}

      {/* Inline Birthday / Appointment / Event Editor */}
      {showDateForm && isAdmin ? (
        <section className="hg-card" aria-label="Birthday or appointment editor">
          <div className="hg-card-header">
            <h3 className="hg-card-title">
              {editingDateId ? "Edit Important Date" : "Add Birthday, Appointment, or Event"}
            </h3>
            <button type="button" className="hg-btn hg-btn-sm" onClick={() => setShowDateForm(false)}>
              Close
            </button>
          </div>
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              const ok = editingDateId
                ? await onUpdateDate(editingDateId, {
                    title: dateTitle.trim(),
                    category: dateCategory,
                    date_mm_dd: dateMmDd.trim() || undefined,
                    full_date_local: dateFullIso.trim() || undefined,
                    event_time_local: dateTime.trim() || undefined,
                    location: dateLocation.trim() || undefined,
                    description: dateDescription.trim() || undefined,
                  })
                : await onCreateDate({
                    title: dateTitle.trim(),
                    category: dateCategory,
                    date_mm_dd: dateMmDd.trim() || undefined,
                    full_date_local: dateFullIso.trim() || undefined,
                    event_time_local: dateTime.trim() || undefined,
                    location: dateLocation.trim() || undefined,
                    description: dateDescription.trim() || undefined,
                  });
              if (ok) {
                setShowDateForm(false);
                setEditingDateId(null);
              }
            }}
          >
            <div className="hg-form-grid">
              <label className="hg-field">
                <span>Title</span>
                <input
                  className="hg-input"
                  value={dateTitle}
                  onChange={(e) => setDateTitle(e.target.value)}
                  required
                />
              </label>
              <label className="hg-field">
                <span>Type</span>
                <select
                  className="hg-input"
                  value={dateCategory}
                  onChange={(e) =>
                    setDateCategory(
                      e.target.value as
                        | "BIRTHDAY"
                        | "APPOINTMENT"
                        | "FAMILY_EVENT"
                        | "SCHOOL_HOLIDAY",
                    )
                  }
                >
                  <option value="BIRTHDAY">Birthday</option>
                  <option value="APPOINTMENT">Appointment</option>
                  <option value="FAMILY_EVENT">Family Event</option>
                  <option value="SCHOOL_HOLIDAY">School Holiday</option>
                </select>
              </label>
              <label className="hg-field">
                <span>MM-DD (for annual birthdays)</span>
                <input
                  className="hg-input"
                  placeholder="02-29"
                  value={dateMmDd}
                  onChange={(e) => setDateMmDd(e.target.value)}
                />
              </label>
              <label className="hg-field">
                <span>Exact Date</span>
                <input
                  className="hg-input"
                  type="date"
                  value={dateFullIso}
                  onChange={(e) => setDateFullIso(e.target.value)}
                />
              </label>
              <label className="hg-field">
                <span>Time (optional)</span>
                <input
                  className="hg-input"
                  type="time"
                  value={dateTime}
                  onChange={(e) => setDateTime(e.target.value)}
                />
              </label>
              <label className="hg-field">
                <span>Location (optional)</span>
                <input
                  className="hg-input"
                  value={dateLocation}
                  onChange={(e) => setDateLocation(e.target.value)}
                />
              </label>
            </div>
            <div className="hg-row-actions" style={{ marginTop: "0.75rem" }}>
              <button type="submit" className="hg-btn hg-btn-primary hg-btn-sm" disabled={busy}>
                Save
              </button>
            </div>
          </form>
        </section>
      ) : null}

      {/* 7. UPCOMING EVENTS */}
      {section === "events" ? (
        <section className="hg-card" aria-label="Upcoming Events">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Family &amp; School Events</p>
              <h3 className="hg-card-title">Upcoming Events ({overview?.events.length ?? 0})</h3>
            </div>
            {isAdmin ? (
              <button
                type="button"
                className="hg-btn hg-btn-primary hg-btn-sm"
                disabled={busy}
                onClick={() => {
                  setEditingDateId(null);
                  setDateCategory("FAMILY_EVENT");
                  setDateTitle("");
                  setDateFullIso(overview?.local_date ?? "");
                  setDateMmDd("");
                  setDateTime("");
                  setDateLocation("");
                  setShowDateForm(true);
                }}
              >
                + Add Event
              </button>
            ) : null}
          </div>
          {(overview?.events ?? []).length === 0 ? (
            <p className="hg-small">No upcoming events scheduled.</p>
          ) : (
            <ul className="hg-clean-list">
              {(overview?.events ?? []).map((ev) => (
                <li key={ev.id} className="hg-planner-item-card">
                  <div>
                    <strong>{ev.title}</strong> <span className="hg-badge">{ev.source_type}</span>
                    <div className="hg-small">
                      {ev.event_date_local ?? "Undated"}
                      {ev.event_time_local ? ` · ${ev.event_time_local}` : ""}
                      {ev.location ? ` · ${ev.location}` : ""}
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
      ) : null}

      {/* 8. COMPLETED */}
      {section === "completed" ? (
        <section className="hg-card" aria-label="Completed Tasks">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Verified Archive</p>
              <h3 className="hg-card-title">Completed Tasks ({overview?.completed_tasks.length ?? 0})</h3>
            </div>
          </div>
          {(overview?.completed_tasks ?? []).length === 0 ? (
            <p className="hg-small">No completed tasks yet.</p>
          ) : (
            <ul className="hg-clean-list">
              {(overview?.completed_tasks ?? []).map((c) => (
                <li key={c.id} className="hg-planner-item-card">
                  <div>
                    <strong>{c.title}</strong>{" "}
                    <span className="hg-badge hg-badge-ok">
                      {c.verification_status ?? "COMPLETED"}
                    </span>
                    <div className="hg-small">
                      Completed by {c.completed_by ?? "Household"}
                      {c.completed_at_utc ? ` · ${formatLocalTime(c.completed_at_utc)}` : ""}
                    </div>
                  </div>
                  <div className="hg-row-actions">
                    {isAdmin && c.verification_status !== "PARENT_VERIFIED" ? (
                      <button
                        type="button"
                        className="hg-btn hg-btn-ok hg-btn-sm"
                        disabled={busy}
                        onClick={() => onCompleteTask(c.id, "PARENT_VERIFIED")}
                      >
                        Verify as Parent
                      </button>
                    ) : null}
                    <button
                      type="button"
                      className="hg-btn hg-btn-sm"
                      disabled={busy}
                      onClick={() => onReopenTask(c.id)}
                    >
                      Reopen
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
      ) : null}

      {/* 9. GMAIL INTELLIGENCE & PARENT REVIEW CENTRE */}
      {section === "review" && isAdmin ? (
        <section className="hg-card" aria-label="Gmail and Parent Review Centre">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Authorised Gmail Extraction · Human Approval Required</p>
              <h3 className="hg-card-title">
                Gmail &amp; Parent Review ({overview?.parent_review.length ?? 0} pending)
              </h3>
              <p className="hg-small">
                Only verified trusted senders generate candidates. Raw email bodies are never
                stored, and unapproved emails never become active tasks automatically.
              </p>
            </div>
            <span className={`hg-badge ${stepUpValid ? "hg-badge-ok" : "hg-badge-warn"}`}>
              {stepUpValid ? "Step-Up Active" : "Step-Up Required"}
            </span>
          </div>

          {!stepUpValid && onStepUp ? (
            <div className="hg-alert-banner hg-alert-banner-warn" style={{ marginBottom: "0.85rem" }}>
              <div style={{ width: "100%" }}>
                <strong>Step-up verification required before approving Gmail candidates</strong>
                <form
                  style={{ marginTop: "0.5rem" }}
                  onSubmit={(e) => {
                    e.preventDefault();
                    onStepUp(stepUpPassword, stepUpTotp);
                    setStepUpPassword("");
                    setStepUpTotp("");
                  }}
                >
                  <div className="hg-form-grid">
                    <input
                      className="hg-input"
                      type="password"
                      placeholder="Parent password"
                      value={stepUpPassword}
                      onChange={(e) => setStepUpPassword(e.target.value)}
                      required
                    />
                    {totpEnabled ? (
                      <input
                        className="hg-input"
                        placeholder="6-digit authenticator code"
                        value={stepUpTotp}
                        onChange={(e) => setStepUpTotp(e.target.value)}
                        required
                      />
                    ) : null}
                  </div>
                  <div className="hg-row-actions" style={{ marginTop: "0.5rem" }}>
                    <button type="submit" className="hg-btn hg-btn-primary hg-btn-sm" disabled={busy}>
                      Verify Identity
                    </button>
                  </div>
                </form>
              </div>
            </div>
          ) : null}

          {editingCand ? (
            <form
              className="hg-exp-detail-box"
              style={{ marginBottom: "0.9rem", borderColor: "var(--hg-terracotta)" }}
              onSubmit={async (e) => {
                e.preventDefault();
                const ok = await onEditCandidate(editingCand.id, {
                  title: candTitle.trim(),
                  event_date_local: candDate.trim() || undefined,
                  deadline_local: candDate.trim() || undefined,
                  event_time_local: candTime.trim() || undefined,
                  priority: candPriority,
                  clear_uncertainty: true,
                });
                if (ok) setEditingCand(null);
              }}
            >
              <strong>Edit Candidate Before Approval</strong>
              <div className="hg-form-grid" style={{ marginTop: "0.5rem" }}>
                <input
                  className="hg-input"
                  value={candTitle}
                  onChange={(e) => setCandTitle(e.target.value)}
                  required
                />
                <input
                  className="hg-input"
                  type="date"
                  value={candDate}
                  onChange={(e) => setCandDate(e.target.value)}
                />
                <input
                  className="hg-input"
                  type="time"
                  value={candTime}
                  onChange={(e) => setCandTime(e.target.value)}
                />
                <select
                  className="hg-input"
                  value={candPriority}
                  onChange={(e) => setCandPriority(e.target.value as IntelPriority)}
                >
                  <option value="LOW">LOW</option>
                  <option value="NORMAL">NORMAL</option>
                  <option value="HIGH">HIGH</option>
                  <option value="CRITICAL">CRITICAL</option>
                </select>
              </div>
              <div className="hg-row-actions" style={{ marginTop: "0.55rem" }}>
                <button type="submit" className="hg-btn hg-btn-primary hg-btn-sm" disabled={busy}>
                  Save Changes
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  onClick={() => setEditingCand(null)}
                >
                  Cancel
                </button>
              </div>
            </form>
          ) : null}

          {(overview?.parent_review ?? []).length === 0 ? (
            <p className="hg-small">No Gmail-extracted candidates pending review.</p>
          ) : (
            <div className="hg-task-stack">
              {(overview?.parent_review ?? []).map((cand) => (
                <article key={cand.id} className="hg-planner-item-card">
                  <div>
                    <div className="hg-planner-item-title-row">
                      <strong>{cand.title}</strong>
                      <span className="hg-badge">{cand.record_type}</span>
                      <span className={priorityClass(cand.priority)}>{cand.priority}</span>
                      <span className="hg-badge hg-badge-ok">
                        {cand.sender_verified ? "Verified Sender" : "Unverified"}
                      </span>
                    </div>
                    <div className="hg-small" style={{ marginTop: "0.2rem" }}>
                      Date: {cand.event_date_local ?? cand.deadline_local ?? "Needs date"}
                      {cand.event_time_local ? ` · ${cand.event_time_local}` : ""} · Confidence:{" "}
                      {Math.round(cand.confidence * 100)}% · Sender: {cand.sender ?? "unknown"}
                      {cand.original_subject ? ` · Subject: "${cand.original_subject}"` : ""}
                    </div>
                    <div className="hg-row-actions" style={{ marginTop: "0.5rem", flexWrap: "wrap" }}>
                      <button
                        type="button"
                        className="hg-btn hg-btn-ok hg-btn-sm"
                        disabled={busy || !stepUpValid}
                        onClick={() => onApproveCandidate(cand.id, "PLANNER")}
                      >
                        Approve to Planner
                      </button>
                      <button
                        type="button"
                        className="hg-btn hg-btn-sm"
                        disabled={busy || !stepUpValid}
                        onClick={() => onApproveCandidate(cand.id, "CALENDAR")}
                      >
                        Approve to Calendar
                      </button>
                      <button
                        type="button"
                        className="hg-btn hg-btn-sm"
                        disabled={busy || !stepUpValid}
                        onClick={() => onApproveCandidate(cand.id, "TASK")}
                      >
                        Convert to Task
                      </button>
                      <button
                        type="button"
                        className="hg-btn hg-btn-sm"
                        disabled={busy || !stepUpValid}
                        onClick={() => {
                          setEditingCand(cand);
                          setCandTitle(cand.title);
                          setCandDate(cand.event_date_local ?? cand.deadline_local ?? "");
                          setCandTime(cand.event_time_local ?? "");
                          setCandPriority(cand.priority);
                        }}
                      >
                        Edit Before Approval
                      </button>
                      <button
                        type="button"
                        className="hg-btn hg-btn-danger-outline hg-btn-sm"
                        disabled={busy || !stepUpValid}
                        onClick={() => onRejectCandidate(cand.id)}
                      >
                        Reject
                      </button>
                    </div>
                  </div>
                </article>
              ))}
            </div>
          )}
        </section>
      ) : null}
    </div>
  );
}
