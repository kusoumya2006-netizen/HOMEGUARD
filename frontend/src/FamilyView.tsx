import { useState } from "react";
import type {
  FamilyMemberRole,
  HouseholdOverviewResponse,
  Role,
} from "./types.ts";

export interface FamilyViewProps {
  role: Role;
  overview: HouseholdOverviewResponse | null;
  busy: boolean;
  onUpdateHousehold: (payload: { name: string }) => Promise<boolean> | void;
  onAddMember: (payload: {
    display_name: string;
    member_role: FamilyMemberRole;
    birthday_mm_dd?: string | null;
    private_notes?: string | null;
    visibility_scope: "HOUSEHOLD_SHARED" | "PARENT_PRIVATE";
  }) => Promise<boolean> | void;
  onRemoveMember: (memberId: string) => void;
  onCreateAnnouncement: (payload: {
    title: string;
    body: string;
    audience: "ALL_MEMBERS" | "ADULTS_ONLY" | "CHILDREN";
    pinned: boolean;
  }) => Promise<boolean> | void;
  onAddDate: (payload: {
    title: string;
    date_mm_dd: string;
    category: "BIRTHDAY" | "SCHOOL_HOLIDAY" | "APPOINTMENT" | "FAMILY_EVENT";
    visibility_scope: "HOUSEHOLD_SHARED" | "PARENT_PRIVATE";
  }) => Promise<boolean> | void;
}

export function FamilyView({
  role,
  overview,
  busy,
  onUpdateHousehold,
  onAddMember,
  onRemoveMember,
  onCreateAnnouncement,
  onAddDate,
}: FamilyViewProps) {
  const isAdmin = role === "ADMIN_PARENT";
  const [householdName, setHouseholdName] = useState(overview?.household.name ?? "Primary Household");
  const [memberName, setMemberName] = useState("");
  const [memberRole, setMemberRole] = useState<FamilyMemberRole>("CHILD");
  const [birthday, setBirthday] = useState("");
  const [privateNotes, setPrivateNotes] = useState("");
  const [memberScope, setMemberScope] = useState<"HOUSEHOLD_SHARED" | "PARENT_PRIVATE">(
    "HOUSEHOLD_SHARED",
  );
  const [annTitle, setAnnTitle] = useState("");
  const [annBody, setAnnBody] = useState("");
  const [annAudience, setAnnAudience] = useState<"ALL_MEMBERS" | "ADULTS_ONLY" | "CHILDREN">(
    "ALL_MEMBERS",
  );
  const [dateTitle, setDateTitle] = useState("");
  const [dateMmDd, setDateMmDd] = useState("");
  const [dateCategory, setDateCategory] = useState<
    "BIRTHDAY" | "SCHOOL_HOLIDAY" | "APPOINTMENT" | "FAMILY_EVENT"
  >("BIRTHDAY");
  const [dateScope, setDateScope] = useState<"HOUSEHOLD_SHARED" | "PARENT_PRIVATE">(
    "HOUSEHOLD_SHARED",
  );

  return (
    <div className="hg-stack">
      <section className="hg-card" aria-label="Household profile and members">
        <div className="hg-card-header">
          <div>
            <p className="hg-eyebrow">Family Intelligence</p>
            <h2 className="hg-card-title">{overview?.household.name ?? "Primary Household"}</h2>
            <p className="hg-small">
              Role-isolated member profiles, schedules, birthdays, and household announcements stored
              locally in SQLCipher.
            </p>
          </div>
          <span className="hg-badge">
            {isAdmin ? "Full Adult View" : "Shared Household View (Private Notes Hidden)"}
          </span>
        </div>

        {isAdmin ? (
          <form
            className="hg-exp-inline-form"
            style={{ marginBottom: "1rem" }}
            onSubmit={async (e) => {
              e.preventDefault();
              if (!householdName.trim()) return;
              await onUpdateHousehold({ name: householdName.trim() });
            }}
          >
            <input
              className="hg-input"
              aria-label="Household name"
              value={householdName}
              onChange={(e) => setHouseholdName(e.target.value)}
              placeholder="Household name"
              required
            />
            <button type="submit" className="hg-btn hg-btn-sm" disabled={busy}>
              Rename household
            </button>
          </form>
        ) : null}

        <div className="hg-task-stack">
          {(overview?.members ?? []).map((m) => (
            <div key={m.id} className="hg-health-row">
              <div>
                <strong>{m.display_name}</strong>{" "}
                <span className="hg-badge">{m.member_role}</span>
                {m.visibility_scope === "PARENT_PRIVATE" ? (
                  <span className="hg-badge hg-badge-warn" style={{ marginLeft: "0.35rem" }}>
                    Parent Private
                  </span>
                ) : null}
                <div className="hg-small" style={{ marginTop: "0.2rem" }}>
                  {m.birthday_mm_dd ? `Birthday: ${m.birthday_mm_dd}` : "No birthday set"}
                  {isAdmin && m.private_notes ? ` · Note: ${m.private_notes}` : ""}
                </div>
              </div>
              {isAdmin && m.id !== "member-child-1" ? (
                <button
                  type="button"
                  className="hg-btn hg-btn-sm hg-btn-danger-outline"
                  disabled={busy}
                  onClick={() => onRemoveMember(m.id)}
                >
                  Remove
                </button>
              ) : null}
            </div>
          ))}
        </div>

        {isAdmin ? (
          <form
            style={{ marginTop: "1rem", borderTop: "1px solid var(--hg-border)", paddingTop: "0.9rem" }}
            onSubmit={async (e) => {
              e.preventDefault();
              if (!memberName.trim()) return;
              const ok = await onAddMember({
                display_name: memberName.trim(),
                member_role: memberRole,
                birthday_mm_dd: birthday.trim() || null,
                private_notes: privateNotes.trim() || null,
                visibility_scope: memberScope,
              });
              if (ok !== false) {
                setMemberName("");
                setBirthday("");
                setPrivateNotes("");
              }
            }}
          >
            <strong>Add family member</strong>
            <div className="hg-form-grid">
              <input
                className="hg-input"
                placeholder="Name (e.g. Maya)"
                value={memberName}
                onChange={(e) => setMemberName(e.target.value)}
                required
              />
              <select
                className="hg-input"
                value={memberRole}
                onChange={(e) => setMemberRole(e.target.value as FamilyMemberRole)}
              >
                <option value="CHILD">Child</option>
                <option value="ADULT">Adult</option>
                <option value="ADMIN_PARENT">Parent</option>
                <option value="GRANDPARENT">Grandparent</option>
                <option value="CAREGIVER">Caregiver</option>
                <option value="GUEST">Guest</option>
              </select>
              <input
                className="hg-input"
                placeholder="Birthday MM-DD (optional)"
                value={birthday}
                onChange={(e) => setBirthday(e.target.value)}
              />
              <input
                className="hg-input"
                placeholder="Private parent note (optional)"
                value={privateNotes}
                onChange={(e) => setPrivateNotes(e.target.value)}
              />
              <select
                className="hg-input"
                value={memberScope}
                onChange={(e) =>
                  setMemberScope(e.target.value as "HOUSEHOLD_SHARED" | "PARENT_PRIVATE")
                }
              >
                <option value="HOUSEHOLD_SHARED">Shared profile</option>
                <option value="PARENT_PRIVATE">Parent-private profile</option>
              </select>
            </div>
            <div className="hg-actions">
              <button type="submit" className="hg-btn hg-btn-primary hg-btn-sm" disabled={busy}>
                Add member
              </button>
            </div>
          </form>
        ) : null}
      </section>

      <div className="hg-grid-2">
        <section className="hg-card" aria-label="Household announcements">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Household Board</p>
              <h2 className="hg-card-title">Announcements</h2>
            </div>
          </div>
          {(overview?.announcements ?? []).length === 0 ? (
            <p className="hg-muted">No announcements posted yet.</p>
          ) : (
            <div className="hg-task-stack">
              {(overview?.announcements ?? []).map((a) => (
                <div key={a.id} className="hg-exp-detail-box">
                  <div className="hg-task-top">
                    <strong>{a.title}</strong>
                    <span className="hg-badge">{a.audience}</span>
                  </div>
                  <p className="hg-small" style={{ marginTop: "0.3rem" }}>
                    {a.body}
                  </p>
                </div>
              ))}
            </div>
          )}

          {isAdmin ? (
            <form
              style={{ marginTop: "0.9rem" }}
              onSubmit={async (e) => {
                e.preventDefault();
                if (!annTitle.trim() || !annBody.trim()) return;
                const ok = await onCreateAnnouncement({
                  title: annTitle.trim(),
                  body: annBody.trim(),
                  audience: annAudience,
                  pinned: true,
                });
                if (ok !== false) {
                  setAnnTitle("");
                  setAnnBody("");
                }
              }}
            >
              <div className="hg-form-grid">
                <input
                  className="hg-input"
                  placeholder="Announcement title"
                  value={annTitle}
                  onChange={(e) => setAnnTitle(e.target.value)}
                  required
                />
                <input
                  className="hg-input"
                  placeholder="Message"
                  value={annBody}
                  onChange={(e) => setAnnBody(e.target.value)}
                  required
                />
                <select
                  className="hg-input"
                  value={annAudience}
                  onChange={(e) =>
                    setAnnAudience(
                      e.target.value as "ALL_MEMBERS" | "ADULTS_ONLY" | "CHILDREN",
                    )
                  }
                >
                  <option value="ALL_MEMBERS">All members</option>
                  <option value="CHILDREN">Children</option>
                  <option value="ADULTS_ONLY">Adults only</option>
                </select>
              </div>
              <div className="hg-actions">
                <button type="submit" className="hg-btn hg-btn-sm" disabled={busy}>
                  Post announcement
                </button>
              </div>
            </form>
          ) : null}
        </section>

        <section className="hg-card" aria-label="Birthdays and important dates">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Calendar Highlights</p>
              <h2 className="hg-card-title">Birthdays &amp; important dates</h2>
            </div>
          </div>
          {(overview?.important_dates ?? []).length === 0 ? (
            <p className="hg-muted">No important dates added yet.</p>
          ) : (
            <div className="hg-task-stack">
              {(overview?.important_dates ?? []).map((d) => (
                <div key={d.id} className="hg-health-row">
                  <div>
                    <strong>{d.title}</strong>
                    <div className="hg-small">
                      {d.full_date_local ? `${d.full_date_local} (${d.date_mm_dd})` : d.date_mm_dd}{" "}
                      · {d.category}
                    </div>
                  </div>
                  <span className="hg-badge">
                    {d.visibility_scope === "PARENT_PRIVATE" ? "Private" : "Shared"}
                  </span>
                </div>
              ))}
            </div>
          )}

          {isAdmin ? (
            <form
              style={{ marginTop: "0.9rem" }}
              onSubmit={async (e) => {
                e.preventDefault();
                if (!dateTitle.trim() || !dateMmDd.trim()) return;
                const ok = await onAddDate({
                  title: dateTitle.trim(),
                  date_mm_dd: dateMmDd.trim(),
                  category: dateCategory,
                  visibility_scope: dateScope,
                });
                if (ok !== false) {
                  setDateTitle("");
                  setDateMmDd("");
                }
              }}
            >
              <div className="hg-form-grid">
                <input
                  className="hg-input"
                  placeholder="Event / birthday title"
                  value={dateTitle}
                  onChange={(e) => setDateTitle(e.target.value)}
                  required
                />
                <input
                  className="hg-input"
                  placeholder="Date MM-DD (e.g. 09-14)"
                  value={dateMmDd}
                  onChange={(e) => setDateMmDd(e.target.value)}
                  required
                />
                <select
                  className="hg-input"
                  value={dateCategory}
                  onChange={(e) =>
                    setDateCategory(
                      e.target.value as
                        | "BIRTHDAY"
                        | "SCHOOL_HOLIDAY"
                        | "APPOINTMENT"
                        | "FAMILY_EVENT",
                    )
                  }
                >
                  <option value="BIRTHDAY">Birthday</option>
                  <option value="SCHOOL_HOLIDAY">School Holiday</option>
                  <option value="APPOINTMENT">Appointment</option>
                  <option value="FAMILY_EVENT">Family Event</option>
                </select>
                <select
                  className="hg-input"
                  value={dateScope}
                  onChange={(e) =>
                    setDateScope(e.target.value as "HOUSEHOLD_SHARED" | "PARENT_PRIVATE")
                  }
                >
                  <option value="HOUSEHOLD_SHARED">Shared</option>
                  <option value="PARENT_PRIVATE">Parent Private</option>
                </select>
              </div>
              <div className="hg-actions">
                <button type="submit" className="hg-btn hg-btn-sm" disabled={busy}>
                  Save date
                </button>
              </div>
            </form>
          ) : null}
        </section>
      </div>
    </div>
  );
}
