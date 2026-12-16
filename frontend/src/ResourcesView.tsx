import { useState } from "react";
import type { HouseholdResourceItem, Role } from "./types.ts";

export interface ResourcesViewProps {
  role: Role;
  resources: HouseholdResourceItem[];
  busy: boolean;
  onAddResource: (payload: {
    name: string;
    category: "GROCERY" | "PANTRY" | "ESSENTIAL";
    quantity: number;
    unit: string;
    low_stock_threshold: number;
    expires_on_local?: string | null;
    is_recurring: boolean;
  }) => Promise<boolean> | void;
  onAdjustQuantity: (id: string, delta: number) => void;
  onDeleteResource: (id: string) => void;
}

export function ResourcesView({
  role,
  resources,
  busy,
  onAddResource,
  onAdjustQuantity,
  onDeleteResource,
}: ResourcesViewProps) {
  const isAdmin = role === "ADMIN_PARENT";
  const [name, setName] = useState("");
  const [category, setCategory] = useState<"GROCERY" | "PANTRY" | "ESSENTIAL">("GROCERY");
  const [quantity, setQuantity] = useState("1");
  const [unit, setUnit] = useState("item");
  const [threshold, setThreshold] = useState("1");
  const [expiresOn, setExpiresOn] = useState("");
  const [recurring, setRecurring] = useState(false);

  const lowStockItems = resources.filter((r) => r.low_stock || r.in_shopping_list);

  return (
    <div className="hg-stack">
      <section className="hg-card" aria-label="Household resources, pantry, and grocery list">
        <div className="hg-card-header">
          <div>
            <p className="hg-eyebrow">Household Resources</p>
            <h2 className="hg-card-title">Grocery list, pantry inventory &amp; essentials</h2>
          </div>
          <div className="hg-row-actions">
            <span className="hg-badge">Total items: {resources.length}</span>
            {lowStockItems.length > 0 ? (
              <span className="hg-badge hg-badge-warn">Low stock / Buy: {lowStockItems.length}</span>
            ) : null}
          </div>
        </div>

        {resources.length === 0 ? (
          <p className="hg-muted">No pantry or grocery items recorded yet.</p>
        ) : (
          <div className="hg-task-stack">
            {resources.map((item) => (
              <div key={item.id} className="hg-health-row">
                <div>
                  <strong>{item.name}</strong>{" "}
                  <span className="hg-badge">{item.category}</span>
                  {item.is_recurring ? (
                    <span className="hg-badge" style={{ marginLeft: "0.35rem" }}>
                      Recurring
                    </span>
                  ) : null}
                  {item.low_stock ? (
                    <span className="hg-badge hg-badge-warn" style={{ marginLeft: "0.35rem" }}>
                      Low Stock
                    </span>
                  ) : null}
                  <div className="hg-small" style={{ marginTop: "0.2rem" }}>
                    Qty: <strong>{item.quantity}</strong> {item.unit} (alert &le; {item.low_stock_threshold})
                    {item.expires_on_local ? ` · Expires ${item.expires_on_local}` : ""}
                  </div>
                </div>
                <div className="hg-row-actions">
                  <button
                    type="button"
                    className="hg-btn hg-btn-sm"
                    disabled={busy || item.quantity <= 0}
                    onClick={() => onAdjustQuantity(item.id, -1)}
                  >
                    -1
                  </button>
                  <button
                    type="button"
                    className="hg-btn hg-btn-sm"
                    disabled={busy}
                    onClick={() => onAdjustQuantity(item.id, 1)}
                  >
                    +1
                  </button>
                  {isAdmin ? (
                    <button
                      type="button"
                      className="hg-btn hg-btn-sm hg-btn-danger-outline"
                      disabled={busy}
                      onClick={() => onDeleteResource(item.id)}
                    >
                      Remove
                    </button>
                  ) : null}
                </div>
              </div>
            ))}
          </div>
        )}

        <form
          style={{ marginTop: "1rem", borderTop: "1px solid var(--hg-border)", paddingTop: "0.9rem" }}
          onSubmit={async (e) => {
            e.preventDefault();
            if (!name.trim()) return;
            const ok = await onAddResource({
              name: name.trim(),
              category,
              quantity: Math.max(0, Number(quantity) || 0),
              unit: unit.trim() || "item",
              low_stock_threshold: Math.max(0, Number(threshold) || 0),
              expires_on_local: expiresOn.trim() || null,
              is_recurring: recurring,
            });
            if (ok !== false) {
              setName("");
              setQuantity("1");
              setExpiresOn("");
              setRecurring(false);
            }
          }}
        >
          <strong>Add grocery / pantry item</strong>
          <div className="hg-form-grid">
            <input
              className="hg-input"
              placeholder="Item name (e.g. Whole Milk)"
              value={name}
              onChange={(e) => setName(e.target.value)}
              required
            />
            <select
              className="hg-input"
              value={category}
              onChange={(e) => setCategory(e.target.value as "GROCERY" | "PANTRY" | "ESSENTIAL")}
            >
              <option value="GROCERY">Grocery</option>
              <option value="PANTRY">Pantry</option>
              <option value="ESSENTIAL">Essential</option>
            </select>
            <input
              className="hg-input"
              type="number"
              min={0}
              value={quantity}
              onChange={(e) => setQuantity(e.target.value)}
              aria-label="Quantity"
            />
            <input
              className="hg-input"
              value={unit}
              onChange={(e) => setUnit(e.target.value)}
              placeholder="Unit (e.g. carton)"
            />
            <input
              className="hg-input"
              type="number"
              min={0}
              value={threshold}
              onChange={(e) => setThreshold(e.target.value)}
              aria-label="Low stock threshold"
            />
            <input
              className="hg-input"
              type="date"
              value={expiresOn}
              onChange={(e) => setExpiresOn(e.target.value)}
              aria-label="Expiry date"
            />
          </div>
          <label className="hg-checkbox-row" style={{ marginTop: "0.65rem" }}>
            <input
              type="checkbox"
              checked={recurring}
              onChange={(e) => setRecurring(e.target.checked)}
            />
            <span>Recurring household shopping item</span>
          </label>
          <div className="hg-actions">
            <button type="submit" className="hg-btn hg-btn-primary hg-btn-sm" disabled={busy}>
              Save item
            </button>
          </div>
        </form>
      </section>
    </div>
  );
}
