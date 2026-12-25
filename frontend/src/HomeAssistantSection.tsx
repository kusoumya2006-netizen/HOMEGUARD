import { useEffect, useState } from "react";
import { formatLocalTime } from "./formatters.ts";
import type {
  HaAutomationRuleView,
  HaAutomationTriggerType,
  HaClimateControlPayload,
  HaLightControlPayload,
  HaWorkflowSummaryView,
  HomeAssistantClimateDeviceView,
  HomeAssistantIntegrationSnapshotView,
  HomeAssistantLightDeviceView,
  HomeAssistantLockDeviceView,
  HomeAssistantSafetyAlertView,
  HomeAssistantSwitchDeviceView,
  Role,
} from "./types.ts";

type HaCategoryFilter =
  | "ALL"
  | "OVERVIEW"
  | "SECURITY"
  | "CLIMATE"
  | "SWITCH"
  | "LIGHT"
  | "SAFETY"
  | "AUTOMATIONS"
  | "HEALTH"
  | "SENSORS";

export type HaSurfaceMode =
  | "operations"
  | "smart_home"
  | "security"
  | "environment"
  | "safety"
  | "automations"
  | "devices"
  | "integrations";

export interface HomeAssistantSectionProps {
  role: Role;
  haIntegration: HomeAssistantIntegrationSnapshotView | null;
  surfaceMode?: HaSurfaceMode;
  stepUpValid?: boolean;
  totpEnabled?: boolean;
  busy: boolean;
  onConnect: () => Promise<boolean | void> | void;
  onTestConnection: () => Promise<boolean | void> | void;
  onSyncEntities: () => Promise<boolean | void> | void;
  onDisconnect: () => Promise<boolean | void> | void;
  onAllowlistSwitch?: (entityId: string, allowed: boolean) => Promise<boolean | void> | void;
  onControlSwitch?: (
    entityId: string,
    action: "turn_on" | "turn_off" | "toggle",
  ) => Promise<boolean | void> | void;
  onAllowlistEntity?: (entityId: string, allowed: boolean) => Promise<boolean | void> | void;
  onAllowlistEntitiesBatch?: (
    entityIds: string[],
    allowed: boolean,
  ) => Promise<boolean | void> | void;
  onControlClimate?: (
    entityId: string,
    payload: HaClimateControlPayload,
  ) => Promise<boolean | void> | void;
  onControlLight?: (
    entityId: string,
    payload: HaLightControlPayload,
  ) => Promise<boolean | void> | void;
  onControlLock?: (
    entityId: string,
    payload: { action: "lock" | "unlock"; confirm_sensitive: boolean },
  ) => Promise<unknown> | void;
  onAcknowledgeSafetyAlert?: (alertKey: string, note?: string) => Promise<unknown> | void;
  onSaveHaAutomation?: (payload: {
    rule_id?: string | null;
    name: string;
    purpose: string;
    trigger_type: HaAutomationTriggerType;
    target_entity_id: string;
    target_room: string;
    action_domain: "climate" | "light" | "switch" | "lock";
    action_name: string;
    action_params?: Record<string, unknown>;
    conditions?: Record<string, unknown>;
    enabled?: boolean;
    cooldown_seconds?: number;
  }) => Promise<unknown> | void;
  onDeleteHaAutomation?: (ruleId: string) => Promise<unknown> | void;
  onRunHaAutomation?: (ruleId: string) => Promise<unknown> | void;
  onTriggerHaWorkflow?: (
    triggerType: HaAutomationTriggerType,
  ) => Promise<HaWorkflowSummaryView | boolean | void> | void;
  onStepUp?: (password: string, totpCode: string) => Promise<boolean | void> | void;
}

interface CardNotice {
  ok: boolean;
  text: string;
}

type RunEntityActionFn = (
  entityId: string,
  label: string,
  fn: () => Promise<unknown> | void,
) => void;

function haStatusBadgeClass(status: string | undefined): string {
  switch (status) {
    case "CONNECTED":
      return "hg-badge hg-badge-ok";
    case "CONNECTING":
    case "RECONNECTING":
      return "hg-badge hg-badge-warn";
    case "AUTH_FAILED":
    case "ERROR":
      return "hg-badge hg-badge-danger";
    default:
      return "hg-badge";
  }
}

function hexToRgb(hex: string): number[] | null {
  const clean = hex.replace("#", "").trim();
  if (!/^[0-9a-fA-F]{6}$/.test(clean)) {
    return null;
  }
  return [
    Number.parseInt(clean.slice(0, 2), 16),
    Number.parseInt(clean.slice(2, 4), 16),
    Number.parseInt(clean.slice(4, 6), 16),
  ];
}

function rgbToHex(rgb: number[] | null | undefined): string {
  if (!rgb || rgb.length < 3) {
    return "#f59e0b";
  }
  return (
    "#" +
    rgb
      .slice(0, 3)
      .map((n) => Math.max(0, Math.min(255, Math.round(n))).toString(16).padStart(2, "0"))
      .join("")
  );
}

function HaClimateCard({
  cl,
  isAdmin,
  busy,
  cardPending,
  cardNotice,
  stepUpValid,
  authFailed,
  compactMode = false,
  onOpenDetails,
  onAllowlistEntity,
  onControlClimate,
  runEntityAction,
}: {
  cl: HomeAssistantClimateDeviceView;
  isAdmin: boolean;
  busy: boolean;
  cardPending: boolean;
  cardNotice?: CardNotice;
  stepUpValid: boolean;
  authFailed: boolean;
  compactMode?: boolean;
  onOpenDetails?: (entityId: string) => void;
  onAllowlistEntity?: (entityId: string, allowed: boolean) => Promise<boolean | void> | void;
  onControlClimate?: (
    entityId: string,
    payload: HaClimateControlPayload,
  ) => Promise<boolean | void> | void;
  runEntityAction: RunEntityActionFn;
}) {
  const climateDisabled =
    busy || cardPending || !stepUpValid || !cl.online || !cl.allowlisted || authFailed;
  const stepVal = cl.target_temp_step || 1;
  const curTarget = cl.target_temperature ?? 22;
  const [draftTemp, setDraftTemp] = useState<string>(String(curTarget));
  const [draftHumidity, setDraftHumidity] = useState<number>(cl.target_humidity_pct ?? 50);

  useEffect(() => {
    if (cl.target_temperature !== null) {
      setDraftTemp(String(cl.target_temperature));
    }
  }, [cl.target_temperature]);

  const supportsTemp = cl.supports_target_temperature ?? true;
  const supportsFan = cl.supports_fan_mode ?? cl.fan_modes.length > 0;
  const supportsSwing = cl.supports_swing_mode ?? cl.swing_modes.length > 0;
  const supportsSwingH =
    cl.supports_swing_horizontal_mode ?? (cl.swing_horizontal_modes?.length ?? 0) > 0;
  const supportsPreset = cl.supports_preset_mode ?? (cl.preset_modes?.length ?? 0) > 0;
  const supportsHumidity = cl.supports_target_humidity ?? false;
  const isOff = cl.state.toLowerCase() === "off";

  return (
    <article
      key={cl.entity_id}
      className={`hg-ha-device-card ${cl.online ? "" : "hg-ha-device-offline"}`}
    >
      <div style={{ display: "flex", justifyContent: "space-between", gap: "0.4rem", flexWrap: "wrap" }}>
        <div>
          <strong>{cl.friendly_name}</strong>
          <div className="hg-small">
            {compactMode ? (
              <span>{cl.room ?? "Home"} · Air Conditioner</span>
            ) : (
              <>
                Climate · Physical · <code>{cl.entity_id}</code>
              </>
            )}
          </div>
        </div>
        <div style={{ display: "flex", gap: "0.3rem", flexWrap: "wrap", alignItems: "center" }}>
          {cardPending ? <span className="hg-badge hg-badge-warn">Updating…</span> : null}
          <span className={`hg-badge ${cl.online ? (isOff ? "" : "hg-badge-ok") : "hg-badge-danger"}`}>
            {cl.online ? cl.state.toUpperCase() : "UNAVAILABLE"}
          </span>
          {cl.hvac_action ? <span className="hg-badge">{cl.hvac_action}</span> : null}
          {!compactMode ? (
            <span className={`hg-badge ${cl.allowlisted ? "hg-badge-ok" : "hg-badge-warn"}`}>
              {cl.allowlisted ? "Allowlisted" : "Not Allowlisted"}
            </span>
          ) : null}
        </div>
      </div>

      {compactMode ? (
        <div className="hg-ha-card-headline">
          <span className="hg-ha-card-temp">
            {cl.current_temperature !== null
              ? `${cl.current_temperature}${cl.temperature_unit}`
              : "—"}
          </span>
          <span className="hg-small">
            Target:{" "}
            <strong>
              {cl.target_temperature !== null
                ? `${cl.target_temperature}${cl.temperature_unit}`
                : "Off"}
            </strong>
            {cl.humidity_pct !== null ? ` · ${cl.humidity_pct}% humidity` : ""}
            {cl.power_kw !== null ? ` · ${cl.power_kw} kW` : ""}
          </span>
        </div>
      ) : (
        <div className="hg-small">
          Current:{" "}
          <strong>
            {cl.current_temperature !== null
              ? `${cl.current_temperature}${cl.temperature_unit}`
              : "—"}
          </strong>{" "}
          · Target:{" "}
          <strong>
            {cl.target_temperature !== null
              ? `${cl.target_temperature}${cl.temperature_unit}`
              : "Unset"}
          </strong>
          {cl.humidity_pct !== null ? ` · Humidity: ${cl.humidity_pct}%` : ""}
          {cl.outside_temperature !== null
            ? ` · Outside: ${cl.outside_temperature}${cl.temperature_unit}`
            : ""}
          {cl.power_kw !== null ? ` · Power: ${cl.power_kw} kW` : ""}
          {cl.energy_kwh_today !== null ? ` · Today: ${cl.energy_kwh_today} kWh` : ""}
        </div>
      )}

      {!cl.online ? (
        <div className="hg-ha-unavailable-banner">
          Device is unavailable on Home Assistant. Controls restore automatically once it reconnects.
        </div>
      ) : null}

      {!compactMode && cl.paired_power_switch_id ? (
        <div className="hg-small">
          Power switch: <code>{cl.paired_power_switch_id}</code> (
          {cl.paired_power_switch_state ?? "unknown"})
        </div>
      ) : null}

      {cl.last_error_detail || cl.last_error_code ? (
        <div className="hg-small" style={{ color: "var(--hg-crimson)" }}>
          Error ({cl.last_error_code ?? "UNAVAILABLE"}): {cl.last_error_detail}
        </div>
      ) : null}

      {cardNotice ? (
        <div
          className="hg-small"
          style={{ color: cardNotice.ok ? "var(--hg-forest)" : "var(--hg-crimson)" }}
        >
          {cardNotice.text}
        </div>
      ) : null}

      {isAdmin ? (
        <>
          <div className="hg-ha-temp-row">
            {!compactMode && onAllowlistEntity ? (
              <button
                type="button"
                className="hg-btn hg-btn-sm"
                disabled={busy || cardPending || !stepUpValid}
                onClick={() =>
                  runEntityAction(
                    cl.entity_id,
                    cl.allowlisted ? "Removed allowlist" : "Allowlisted",
                    () => onAllowlistEntity(cl.entity_id, !cl.allowlisted),
                  )
                }
              >
                {cl.allowlisted ? "Remove Allowlist" : "Allowlist Climate"}
              </button>
            ) : null}
            {onControlClimate ? (
              <>
                {cl.supports_turn_on !== false ? (
                  <button
                    type="button"
                    className={`hg-btn hg-btn-sm ${isOff ? "hg-btn-primary" : ""}`}
                    disabled={climateDisabled || !isOff}
                    onClick={() =>
                      runEntityAction(cl.entity_id, "Turn ON requested", () =>
                        onControlClimate(cl.entity_id, { action: "turn_on" }),
                      )
                    }
                  >
                    Turn ON
                  </button>
                ) : null}
                {cl.supports_turn_off !== false ? (
                  <button
                    type="button"
                    className="hg-btn hg-btn-sm"
                    disabled={climateDisabled || isOff}
                    onClick={() =>
                      runEntityAction(cl.entity_id, "Turn OFF requested", () =>
                        onControlClimate(cl.entity_id, { action: "turn_off" }),
                      )
                    }
                  >
                    Turn OFF
                  </button>
                ) : null}
              </>
            ) : null}
          </div>

          {onControlClimate && supportsTemp ? (
            <div className="hg-ha-temp-row">
              <button
                type="button"
                className="hg-btn hg-btn-sm"
                disabled={climateDisabled || curTarget - stepVal < cl.min_temp}
                onClick={() =>
                  runEntityAction(cl.entity_id, `Target ${curTarget - stepVal}°`, () =>
                    onControlClimate(cl.entity_id, {
                      action: "set_temperature",
                      temperature: curTarget - stepVal,
                    }),
                  )
                }
              >
                -{stepVal}°
              </button>
              <input
                type="number"
                className="hg-input hg-input-sm"
                style={{ width: "74px" }}
                aria-label={`${cl.friendly_name} target temperature`}
                min={cl.min_temp}
                max={cl.max_temp}
                step={stepVal}
                value={draftTemp}
                disabled={climateDisabled}
                onChange={(e) => setDraftTemp(e.target.value)}
              />
              <button
                type="button"
                className="hg-btn hg-btn-sm"
                disabled={climateDisabled || Number.isNaN(Number(draftTemp))}
                onClick={() => {
                  const val = Number(draftTemp);
                  if (!Number.isNaN(val)) {
                    runEntityAction(cl.entity_id, `Target ${val}${cl.temperature_unit}`, () =>
                      onControlClimate(cl.entity_id, {
                        action: "set_temperature",
                        temperature: val,
                      }),
                    );
                  }
                }}
              >
                Set °C
              </button>
              <button
                type="button"
                className="hg-btn hg-btn-sm"
                disabled={climateDisabled || curTarget + stepVal > cl.max_temp}
                onClick={() =>
                  runEntityAction(cl.entity_id, `Target ${curTarget + stepVal}°`, () =>
                    onControlClimate(cl.entity_id, {
                      action: "set_temperature",
                      temperature: curTarget + stepVal,
                    }),
                  )
                }
              >
                +{stepVal}°
              </button>
            </div>
          ) : null}

          {onControlClimate && cl.hvac_modes.length > 0 ? (
            <div className="hg-ha-mode-pills" role="group" aria-label={`${cl.friendly_name} HVAC modes`}>
              {cl.hvac_modes.map((m) => {
                const active = cl.state.toLowerCase() === m.toLowerCase();
                return (
                  <button
                    key={m}
                    type="button"
                    className={`hg-btn hg-btn-sm ${active ? "hg-btn-primary" : "hg-btn-ghost"}`}
                    disabled={climateDisabled || active}
                    onClick={() =>
                      runEntityAction(cl.entity_id, `HVAC mode: ${m}`, () =>
                        onControlClimate(cl.entity_id, {
                          action: "set_hvac_mode",
                          hvac_mode: m,
                        }),
                      )
                    }
                  >
                    {m}
                  </button>
                );
              })}
            </div>
          ) : null}

          {!compactMode && onControlClimate ? (
            <div className="hg-ha-temp-row">
              {supportsFan && cl.fan_modes.length > 0 ? (
                <select
                  className="hg-input hg-input-sm"
                  aria-label={`${cl.friendly_name} fan mode`}
                  value={cl.fan_mode ?? cl.fan_modes[0]}
                  disabled={climateDisabled}
                  onChange={(e) => {
                    const fm = e.target.value;
                    runEntityAction(cl.entity_id, `Fan: ${fm}`, () =>
                      onControlClimate(cl.entity_id, {
                        action: "set_fan_mode",
                        fan_mode: fm,
                      }),
                    );
                  }}
                >
                  {cl.fan_modes.map((fm) => (
                    <option key={fm} value={fm}>
                      Fan: {fm}
                    </option>
                  ))}
                </select>
              ) : null}
              {supportsSwing && cl.swing_modes.length > 0 ? (
                <select
                  className="hg-input hg-input-sm"
                  aria-label={`${cl.friendly_name} swing mode`}
                  value={cl.swing_mode ?? cl.swing_modes[0]}
                  disabled={climateDisabled}
                  onChange={(e) => {
                    const sm = e.target.value;
                    runEntityAction(cl.entity_id, `Swing: ${sm}`, () =>
                      onControlClimate(cl.entity_id, {
                        action: "set_swing_mode",
                        swing_mode: sm,
                      }),
                    );
                  }}
                >
                  {cl.swing_modes.map((sm) => (
                    <option key={sm} value={sm}>
                      Swing: {sm}
                    </option>
                  ))}
                </select>
              ) : null}
              {supportsSwingH && (cl.swing_horizontal_modes?.length ?? 0) > 0 ? (
                <select
                  className="hg-input hg-input-sm"
                  aria-label={`${cl.friendly_name} horizontal swing`}
                  value={cl.swing_horizontal_mode ?? cl.swing_horizontal_modes?.[0]}
                  disabled={climateDisabled}
                  onChange={(e) => {
                    const hm = e.target.value;
                    runEntityAction(cl.entity_id, `H-Swing: ${hm}`, () =>
                      onControlClimate(cl.entity_id, {
                        action: "set_swing_horizontal_mode",
                        swing_horizontal_mode: hm,
                      }),
                    );
                  }}
                >
                  {(cl.swing_horizontal_modes ?? []).map((hm) => (
                    <option key={hm} value={hm}>
                      H-Swing: {hm}
                    </option>
                  ))}
                </select>
              ) : null}
              {supportsPreset && (cl.preset_modes?.length ?? 0) > 0 ? (
                <select
                  className="hg-input hg-input-sm"
                  aria-label={`${cl.friendly_name} preset mode`}
                  value={cl.preset_mode ?? cl.preset_modes?.[0]}
                  disabled={climateDisabled}
                  onChange={(e) => {
                    const pm = e.target.value;
                    runEntityAction(cl.entity_id, `Preset: ${pm}`, () =>
                      onControlClimate(cl.entity_id, {
                        action: "set_preset_mode",
                        preset_mode: pm,
                      }),
                    );
                  }}
                >
                  {(cl.preset_modes ?? []).map((pm) => (
                    <option key={pm} value={pm}>
                      Preset: {pm}
                    </option>
                  ))}
                </select>
              ) : null}
              {supportsHumidity ? (
                <label className="hg-small" style={{ display: "inline-flex", gap: "0.3rem", alignItems: "center" }}>
                  <input
                    type="number"
                    className="hg-input hg-input-sm"
                    style={{ width: "68px" }}
                    min={30}
                    max={99}
                    value={draftHumidity}
                    disabled={climateDisabled}
                    onChange={(e) => setDraftHumidity(Number(e.target.value))}
                  />
                  <button
                    type="button"
                    className="hg-btn hg-btn-sm"
                    disabled={climateDisabled}
                    onClick={() =>
                      runEntityAction(cl.entity_id, `Humidity ${draftHumidity}%`, () =>
                        onControlClimate(cl.entity_id, {
                          action: "set_humidity",
                          humidity: draftHumidity,
                        }),
                      )
                    }
                  >
                    Set %RH
                  </button>
                </label>
              ) : null}
            </div>
          ) : null}
        </>
      ) : null}
      {compactMode && onOpenDetails ? (
        <div className="hg-ha-card-footer">
          <span className="hg-small" style={{ opacity: 0.78 }}>
            {!cl.allowlisted && isAdmin
              ? stepUpValid
                ? "Approval needed to control"
                : "Confirm identity to enable"
              : cl.last_updated_utc
                ? `Updated ${formatLocalTime(cl.last_updated_utc)}`
                : "Live status"}
          </span>
          <div style={{ display: "flex", gap: "0.35rem", alignItems: "center" }}>
            {!cl.allowlisted && isAdmin && onAllowlistEntity ? (
              <button
                type="button"
                className="hg-btn hg-btn-sm hg-btn-primary"
                disabled={busy || cardPending || !stepUpValid || authFailed}
                onClick={() =>
                  runEntityAction(cl.entity_id, "Control enabled", () =>
                    onAllowlistEntity(cl.entity_id, true),
                  )
                }
              >
                Allow Control
              </button>
            ) : null}
            <button
              type="button"
              className="hg-btn hg-btn-sm hg-btn-ghost"
              onClick={() => onOpenDetails(cl.entity_id)}
            >
              Details
            </button>
          </div>
        </div>
      ) : null}
    </article>
  );
}

function HaLightCard({
  lt,
  isAdmin,
  busy,
  cardPending,
  cardNotice,
  stepUpValid,
  authFailed,
  compactMode = false,
  onOpenDetails,
  onAllowlistEntity,
  onControlLight,
  runEntityAction,
}: {
  lt: HomeAssistantLightDeviceView;
  isAdmin: boolean;
  busy: boolean;
  cardPending: boolean;
  cardNotice?: CardNotice;
  stepUpValid: boolean;
  authFailed: boolean;
  compactMode?: boolean;
  onOpenDetails?: (entityId: string) => void;
  onAllowlistEntity?: (entityId: string, allowed: boolean) => Promise<boolean | void> | void;
  onControlLight?: (
    entityId: string,
    payload: HaLightControlPayload,
  ) => Promise<boolean | void> | void;
  runEntityAction: RunEntityActionFn;
}) {
  const isOn = lt.state.toLowerCase() === "on";
  const lightDisabled =
    busy || cardPending || !stepUpValid || !lt.online || !lt.allowlisted || authFailed;
  const [draftBrightness, setDraftBrightness] = useState<number>(lt.brightness_pct ?? 80);
  const [draftKelvin, setDraftKelvin] = useState<number>(lt.color_temp_kelvin ?? 3500);
  const [draftColor, setDraftColor] = useState<string>(rgbToHex(lt.rgb_color));

  useEffect(() => {
    if (lt.brightness_pct !== null) {
      setDraftBrightness(lt.brightness_pct);
    }
    if (lt.color_temp_kelvin !== null && lt.color_temp_kelvin !== undefined) {
      setDraftKelvin(lt.color_temp_kelvin);
    }
  }, [lt.brightness_pct, lt.color_temp_kelvin]);

  return (
    <article
      key={lt.entity_id}
      className={`hg-ha-device-card ${lt.online ? "" : "hg-ha-device-offline"}`}
    >
      <div style={{ display: "flex", justifyContent: "space-between", gap: "0.4rem", flexWrap: "wrap" }}>
        <div className="hg-small">
          <strong>{lt.friendly_name}</strong>
          <div>
            {compactMode ? (
              <span>{lt.room ?? "Home"} · Light</span>
            ) : (
              <code>{lt.entity_id}</code>
            )}
          </div>
        </div>
        <div style={{ display: "flex", gap: "0.3rem", flexWrap: "wrap", alignItems: "center" }}>
          {cardPending ? <span className="hg-badge hg-badge-warn">Updating…</span> : null}
          {!compactMode ? <span className="hg-badge">Physical · Light</span> : null}
          <span className={`hg-badge ${lt.online ? (isOn ? "hg-badge-ok" : "") : "hg-badge-danger"}`}>
            {lt.online ? lt.state.toUpperCase() : "UNAVAILABLE"}
          </span>
          {!compactMode ? (
            <span className={`hg-badge ${lt.allowlisted ? "hg-badge-ok" : "hg-badge-warn"}`}>
              {lt.allowlisted ? "Allowlisted" : "Not Allowlisted"}
            </span>
          ) : null}
        </div>
      </div>

      {!lt.online ? (
        <div className="hg-ha-unavailable-banner">
          Light is currently unavailable on Home Assistant. Check power and Wi-Fi — controls restore automatically once reconnected.
        </div>
      ) : (
        <div className="hg-small">
          {compactMode
            ? [
                lt.brightness_pct !== null ? `Brightness: ${lt.brightness_pct}%` : "On/Off light",
                lt.color_temp_kelvin != null ? `${lt.color_temp_kelvin}K` : null,
              ]
                .filter(Boolean)
                .join(" · ")
            : `Modes: ${lt.supported_color_modes.join(", ") || "onoff"}${lt.brightness_pct !== null ? ` · Brightness: ${lt.brightness_pct}%` : ""}${lt.color_temp_kelvin != null ? ` · Temp: ${lt.color_temp_kelvin}K` : ""}`}
        </div>
      )}

      {lt.last_error_detail || lt.last_error_code ? (
        <div className="hg-small" style={{ color: "var(--hg-crimson)" }}>
          Error ({lt.last_error_code ?? "UNAVAILABLE"}): {lt.last_error_detail}
        </div>
      ) : null}

      {cardNotice ? (
        <div
          className="hg-small"
          style={{ color: cardNotice.ok ? "var(--hg-forest)" : "var(--hg-crimson)" }}
        >
          {cardNotice.text}
        </div>
      ) : null}

      {isAdmin ? (
        <div className="hg-ha-temp-row">
          {!compactMode && onAllowlistEntity ? (
            <button
              type="button"
              className="hg-btn hg-btn-sm"
              disabled={busy || cardPending || !stepUpValid}
              onClick={() =>
                runEntityAction(
                  lt.entity_id,
                  lt.allowlisted ? "Removed allowlist" : "Allowlisted",
                  () => onAllowlistEntity(lt.entity_id, !lt.allowlisted),
                )
              }
            >
              {lt.allowlisted ? "Remove Allowlist" : "Allowlist Light"}
            </button>
          ) : null}
          {onControlLight ? (
            <>
              <button
                type="button"
                className="hg-btn hg-btn-primary hg-btn-sm"
                disabled={lightDisabled}
                onClick={() =>
                  runEntityAction(lt.entity_id, isOn ? "Turned OFF" : "Turned ON", () =>
                    onControlLight(lt.entity_id, { action: isOn ? "turn_off" : "turn_on" }),
                  )
                }
              >
                {isOn ? "Turn OFF" : "Turn ON"}
              </button>
              <button
                type="button"
                className="hg-btn hg-btn-sm"
                disabled={lightDisabled}
                onClick={() =>
                  runEntityAction(lt.entity_id, "Toggled", () =>
                    onControlLight(lt.entity_id, { action: "toggle" }),
                  )
                }
              >
                Toggle
              </button>
              {lt.supports_brightness ? (
                <label className="hg-small" style={{ display: "inline-flex", gap: "0.35rem", alignItems: "center" }}>
                  <span>{draftBrightness}%</span>
                  <input
                    type="range"
                    min={1}
                    max={100}
                    value={draftBrightness}
                    disabled={lightDisabled}
                    onChange={(e) => setDraftBrightness(Number(e.target.value))}
                  />
                  <button
                    type="button"
                    className="hg-btn hg-btn-sm"
                    disabled={lightDisabled}
                    onClick={() =>
                      runEntityAction(lt.entity_id, `Brightness ${draftBrightness}%`, () =>
                        onControlLight(lt.entity_id, {
                          action: "turn_on",
                          brightness_pct: draftBrightness,
                        }),
                      )
                    }
                  >
                    Set Brightness
                  </button>
                </label>
              ) : null}
              {!compactMode && lt.supports_color_temp ? (
                <label className="hg-small" style={{ display: "inline-flex", gap: "0.35rem", alignItems: "center" }}>
                  <span>{draftKelvin}K</span>
                  <input
                    type="range"
                    min={lt.min_color_temp_kelvin ?? 2000}
                    max={lt.max_color_temp_kelvin ?? 6500}
                    step={100}
                    value={draftKelvin}
                    disabled={lightDisabled}
                    onChange={(e) => setDraftKelvin(Number(e.target.value))}
                  />
                  <button
                    type="button"
                    className="hg-btn hg-btn-sm"
                    disabled={lightDisabled}
                    onClick={() =>
                      runEntityAction(lt.entity_id, `Color temp ${draftKelvin}K`, () =>
                        onControlLight(lt.entity_id, {
                          action: "turn_on",
                          color_temp_kelvin: draftKelvin,
                        }),
                      )
                    }
                  >
                    Set Temp
                  </button>
                </label>
              ) : null}
              {!compactMode && lt.supports_color ? (
                <label className="hg-small" style={{ display: "inline-flex", gap: "0.35rem", alignItems: "center" }}>
                  <input
                    type="color"
                    aria-label={`${lt.friendly_name} color`}
                    value={draftColor}
                    disabled={lightDisabled}
                    onChange={(e) => setDraftColor(e.target.value)}
                  />
                  <button
                    type="button"
                    className="hg-btn hg-btn-sm"
                    disabled={lightDisabled}
                    onClick={() => {
                      const rgb = hexToRgb(draftColor);
                      if (rgb) {
                        runEntityAction(lt.entity_id, `Color ${draftColor}`, () =>
                          onControlLight(lt.entity_id, {
                            action: "turn_on",
                            rgb_color: rgb,
                          }),
                        );
                      }
                    }}
                  >
                    Set Color
                  </button>
                </label>
              ) : null}
              {!compactMode && lt.supports_effect && (lt.effect_list?.length ?? 0) > 0 ? (
                <select
                  className="hg-input hg-input-sm"
                  aria-label={`${lt.friendly_name} effect`}
                  value={lt.effect ?? lt.effect_list?.[0]}
                  disabled={lightDisabled}
                  onChange={(e) => {
                    const eff = e.target.value;
                    runEntityAction(lt.entity_id, `Effect: ${eff}`, () =>
                      onControlLight(lt.entity_id, {
                        action: "turn_on",
                        effect: eff,
                      }),
                    );
                  }}
                >
                  {(lt.effect_list ?? []).map((eff) => (
                    <option key={eff} value={eff}>
                      Effect: {eff}
                    </option>
                  ))}
                </select>
              ) : null}
            </>
          ) : null}
        </div>
      ) : null}
      {compactMode && onOpenDetails ? (
        <div className="hg-ha-card-footer">
          <span className="hg-small" style={{ opacity: 0.78 }}>
            {!lt.online
              ? "Offline — awaiting reconnection"
              : !lt.allowlisted && isAdmin
                ? stepUpValid
                  ? "Approval needed to control"
                  : "Confirm identity to enable"
                : lt.last_updated_utc
                  ? `Updated ${formatLocalTime(lt.last_updated_utc)}`
                  : "Live status"}
          </span>
          <div style={{ display: "flex", gap: "0.35rem", alignItems: "center" }}>
            {!lt.allowlisted && isAdmin && onAllowlistEntity ? (
              <button
                type="button"
                className="hg-btn hg-btn-sm hg-btn-primary"
                disabled={busy || cardPending || !stepUpValid || authFailed}
                onClick={() =>
                  runEntityAction(lt.entity_id, "Control enabled", () =>
                    onAllowlistEntity(lt.entity_id, true),
                  )
                }
              >
                Allow Control
              </button>
            ) : null}
            <button
              type="button"
              className="hg-btn hg-btn-sm hg-btn-ghost"
              onClick={() => onOpenDetails(lt.entity_id)}
            >
              Details
            </button>
          </div>
        </div>
      ) : null}
    </article>
  );
}

function HaLockCard({
  lk,
  isAdmin,
  busy,
  cardPending,
  cardNotice,
  stepUpValid,
  authFailed,
  compactMode = false,
  onOpenDetails,
  onAllowlistEntity,
  onControlLock,
  runEntityAction,
}: {
  lk: HomeAssistantLockDeviceView;
  isAdmin: boolean;
  busy: boolean;
  cardPending: boolean;
  cardNotice?: CardNotice;
  stepUpValid: boolean;
  authFailed: boolean;
  compactMode?: boolean;
  onOpenDetails?: (entityId: string) => void;
  onAllowlistEntity?: (entityId: string, allowed: boolean) => Promise<boolean | void> | void;
  onControlLock?: (
    entityId: string,
    payload: { action: "lock" | "unlock"; confirm_sensitive: boolean },
  ) => Promise<unknown> | void;
  runEntityAction: RunEntityActionFn;
}) {
  const [confirmingUnlock, setConfirmingUnlock] = useState(false);
  const lockDisabled =
    busy || cardPending || !stepUpValid || !lk.online || !lk.allowlisted || authFailed;
  const isLocked = lk.state.toLowerCase() === "locked";

  const activeAlarms = [
    lk.keypad_duress_alarm ? "Duress Alarm" : null,
    lk.keypad_tamper ? "Tamper" : null,
    lk.keypad_lockout_alarm ? "Keypad Lockout" : null,
    lk.unclosed_alarm ? "Unclosed Door Alarm" : null,
    lk.unlocked_alarm ? "Unlocked Timeout Alarm" : null,
    lk.half_locked ? "Half-Locked" : null,
  ].filter((x): x is string => Boolean(x));

  return (
    <article
      key={lk.entity_id}
      className={`hg-ha-device-card ${lk.online ? "" : "hg-ha-device-offline"}`}
      data-testid={`ha-lock-${lk.entity_id}`}
    >
      <div style={{ display: "flex", justifyContent: "space-between", gap: "0.4rem", flexWrap: "wrap" }}>
        <div className="hg-small">
          <strong>{lk.friendly_name}</strong> · {lk.room}
          {!compactMode ? (
            <div>
              <code>{lk.entity_id}</code>
              {lk.door_entity_id ? (
                <>
                  {" "}
                  · Door contact: <code>{lk.door_entity_id}</code>
                </>
              ) : null}
            </div>
          ) : (
            <div>Front entry smart lock &amp; keypad</div>
          )}
        </div>
        <div style={{ display: "flex", gap: "0.3rem", flexWrap: "wrap", alignItems: "center" }}>
          {cardPending ? <span className="hg-badge hg-badge-warn">Updating…</span> : null}
          <span className={`hg-badge ${isLocked ? "hg-badge-ok" : "hg-badge-warn"}`}>
            {lk.online ? lk.state.toUpperCase() : "UNAVAILABLE"}
          </span>
          <span
            className={`hg-badge ${
              lk.door_state === "open"
                ? "hg-badge-warn"
                : lk.door_state === "closed"
                  ? "hg-badge-ok"
                  : "hg-badge"
            }`}
          >
            Door: {lk.door_state ? lk.door_state.toUpperCase() : "UNKNOWN"}
          </span>
          {lk.monitoring_only ? (
            <span className="hg-badge">Monitoring-only arrival</span>
          ) : null}
          {!compactMode ? (
            <span className={`hg-badge ${lk.allowlisted ? "hg-badge-ok" : "hg-badge-warn"}`}>
              {lk.allowlisted ? "Allowlisted" : "Not Allowlisted"}
            </span>
          ) : null}
        </div>
      </div>

      <div className="hg-small" style={{ marginTop: "0.35rem" }}>
        Availability: <strong>{lk.availability_status}</strong>
        {lk.battery_pct !== null ? ` · Lock Battery: ${lk.battery_pct}%` : ""}
        {lk.keypad_battery_pct !== null ? ` · Keypad Battery: ${lk.keypad_battery_pct}%` : ""}
        {lk.keypad_pir_level !== null ? ` · Keypad PIR: ${lk.keypad_pir_level}` : ""}
        {lk.auto_lock_paused === true ? " · Auto-Lock Paused" : ""}
        {lk.keypad_doorbell_utc ? ` · Doorbell: ${formatLocalTime(lk.keypad_doorbell_utc)}` : ""}
      </div>

      {activeAlarms.length > 0 ? (
        <div className="hg-alert-banner hg-alert-banner-warn" role="alert" style={{ marginTop: "0.45rem" }}>
          <strong>Entry Alert:</strong> {activeAlarms.join(" · ")}
        </div>
      ) : null}

      {lk.bt_proxy_status_note ? (
        <div className="hg-small" style={{ marginTop: "0.3rem", opacity: 0.85 }}>
          {lk.bt_proxy_status_note}
        </div>
      ) : null}

      <div className="hg-small" style={{ marginTop: "0.3rem", opacity: 0.85 }}>
        Note: Lock state changes never auto-confirm child entry; physical door open or explicit
        parent verification is required. AI can never unlock doors.
      </div>

      {cardNotice ? (
        <div
          className="hg-small"
          style={{ color: cardNotice.ok ? "var(--hg-forest)" : "var(--hg-crimson)", marginTop: "0.3rem" }}
        >
          {cardNotice.text}
        </div>
      ) : null}

      {isAdmin ? (
        <div className="hg-ha-temp-row" style={{ marginTop: "0.5rem" }}>
          {!compactMode && onAllowlistEntity ? (
            <button
              type="button"
              className="hg-btn hg-btn-sm"
              disabled={busy || cardPending || !stepUpValid}
              onClick={() =>
                runEntityAction(
                  lk.entity_id,
                  lk.allowlisted ? "Removed lock allowlist" : "Allowlisted Lock",
                  () => onAllowlistEntity(lk.entity_id, !lk.allowlisted),
                )
              }
            >
              {lk.allowlisted ? "Remove Allowlist" : "Allowlist Lock"}
            </button>
          ) : null}
          {onControlLock ? (
            <>
              <button
                type="button"
                className="hg-btn hg-btn-sm hg-btn-primary"
                disabled={lockDisabled}
                onClick={() => {
                  setConfirmingUnlock(false);
                  runEntityAction(lk.entity_id, "Locked & Verified", () =>
                    onControlLock(lk.entity_id, { action: "lock", confirm_sensitive: true }),
                  );
                }}
              >
                Lock Door
              </button>
              <button
                type="button"
                className="hg-btn hg-btn-sm"
                disabled={lockDisabled}
                onClick={() => setConfirmingUnlock((prev) => !prev)}
              >
                Unlock Door
              </button>
            </>
          ) : null}
        </div>
      ) : null}

      {isAdmin && confirmingUnlock ? (
        <div className="hg-exp-detail-box" style={{ marginTop: "0.5rem" }} role="dialog" aria-label="Confirm unlock door">
          <div className="hg-small">
            <strong>Confirm Sensitive Operation:</strong> Unlock <strong>{lk.friendly_name}</strong>?
            This physically unlatches your front door and is logged to AUDIT_LOGS.
          </div>
          <div className="hg-row-actions" style={{ marginTop: "0.45rem" }}>
            <button
              type="button"
              className="hg-btn hg-btn-sm hg-btn-primary"
              disabled={lockDisabled}
              onClick={() => {
                setConfirmingUnlock(false);
                if (onControlLock) {
                  runEntityAction(lk.entity_id, "Unlocked & Verified", () =>
                    onControlLock(lk.entity_id, { action: "unlock", confirm_sensitive: true }),
                  );
                }
              }}
            >
              Confirm Unlock
            </button>
            <button
              type="button"
              className="hg-btn hg-btn-sm hg-btn-ghost"
              onClick={() => setConfirmingUnlock(false)}
            >
              Cancel
            </button>
          </div>
        </div>
      ) : null}
      {compactMode && onOpenDetails ? (
        <div className="hg-ha-card-footer">
          <span className="hg-small" style={{ opacity: 0.78 }}>
            {!lk.allowlisted && isAdmin
              ? stepUpValid
                ? "Individual approval required"
                : "Confirm identity to enable"
              : lk.last_updated_utc
                ? `Updated ${formatLocalTime(lk.last_updated_utc)}`
                : "Live status"}
          </span>
          <div style={{ display: "flex", gap: "0.35rem", alignItems: "center" }}>
            {!lk.allowlisted && isAdmin && onAllowlistEntity ? (
              <button
                type="button"
                className="hg-btn hg-btn-sm hg-btn-primary"
                disabled={busy || cardPending || !stepUpValid || authFailed}
                onClick={() =>
                  runEntityAction(lk.entity_id, "Lock control enabled", () =>
                    onAllowlistEntity(lk.entity_id, true),
                  )
                }
              >
                Allow Lock
              </button>
            ) : null}
            <button
              type="button"
              className="hg-btn hg-btn-sm hg-btn-ghost"
              onClick={() => onOpenDetails(lk.entity_id)}
            >
              Details
            </button>
          </div>
        </div>
      ) : null}
    </article>
  );
}

function HaSwitchCard({
  sw,
  isAdmin,
  busy,
  cardPending,
  cardNotice,
  stepUpValid,
  authFailed,
  compactMode = false,
  onOpenDetails,
  onAllowlistSwitch,
  onControlSwitch,
  runEntityAction,
}: {
  sw: HomeAssistantSwitchDeviceView;
  isAdmin: boolean;
  busy: boolean;
  cardPending: boolean;
  cardNotice?: CardNotice;
  stepUpValid: boolean;
  authFailed: boolean;
  compactMode?: boolean;
  onOpenDetails?: (entityId: string) => void;
  onAllowlistSwitch?: (entityId: string, allowed: boolean) => Promise<boolean | void> | void;
  onControlSwitch?: (
    entityId: string,
    action: "turn_on" | "turn_off" | "toggle",
  ) => Promise<boolean | void> | void;
  runEntityAction: RunEntityActionFn;
}) {
  const isOn = sw.state.toLowerCase() === "on";
  const actionDisabled =
    busy || cardPending || !stepUpValid || !sw.online || !sw.allowlisted || authFailed;
  return (
    <article
      key={sw.entity_id}
      className={`hg-ha-device-card ${sw.online ? "" : "hg-ha-device-offline"}`}
    >
      <div style={{ display: "flex", justifyContent: "space-between", gap: "0.4rem", flexWrap: "wrap" }}>
        <div>
          <strong>{sw.friendly_name}</strong>
          <div className="hg-small">
            {compactMode ? (
              <span>
                {sw.room ?? "Living Room"} · {sw.is_meross_candidate ? "Smart Plug" : "Switch"}
              </span>
            ) : (
              <>
                Room: <strong>{sw.room ?? "Living Room"}</strong> · <code>{sw.entity_id}</code>
              </>
            )}
          </div>
        </div>
        <div style={{ display: "flex", gap: "0.3rem", flexWrap: "wrap", alignItems: "center" }}>
          {cardPending ? <span className="hg-badge hg-badge-warn">Updating…</span> : null}
          {!compactMode ? <span className="hg-badge">Physical · Home Assistant</span> : null}
          {sw.is_meross_candidate ? (
            <span className="hg-badge hg-badge-ok">Meross Outlet</span>
          ) : null}
          <span className={`hg-badge ${sw.online ? "hg-badge-ok" : "hg-badge-danger"}`}>
            {sw.online ? "Online" : "Unavailable"}
          </span>
          {sw.online ? (
            <span className={`hg-badge ${isOn ? "hg-badge-ok" : ""}`}>{sw.state.toUpperCase()}</span>
          ) : null}
          {!compactMode ? (
            <span className={`hg-badge ${sw.allowlisted ? "hg-badge-ok" : "hg-badge-warn"}`}>
              {sw.allowlisted ? "Allowlisted" : "Not Allowlisted"}
            </span>
          ) : null}
        </div>
      </div>

      {!sw.online ? (
        <div className="hg-ha-unavailable-banner">
          Device is unavailable on Home Assistant. Check power and Wi-Fi connectivity — controls restore automatically once it reconnects.
        </div>
      ) : (
        <div className="hg-small">
          {sw.power_kw !== null && sw.power_kw !== undefined ? `Power: ${sw.power_kw} kW · ` : ""}
          {sw.energy_kwh_today !== null && sw.energy_kwh_today !== undefined
            ? `Today: ${sw.energy_kwh_today} kWh · `
            : ""}
          {sw.signal_strength_pct != null ? `Wi-Fi: ${sw.signal_strength_pct}% · ` : ""}
          Last update: {sw.last_updated_utc ? formatLocalTime(sw.last_updated_utc) : "Unknown"}
        </div>
      )}

      {sw.last_error_detail || sw.last_error_code ? (
        <div className="hg-small" style={{ color: "var(--hg-crimson)" }}>
          Error ({sw.last_error_code ?? "UNAVAILABLE"}):{" "}
          {sw.last_error_detail ?? "Switch unreachable."}
        </div>
      ) : null}

      {cardNotice ? (
        <div
          className="hg-small"
          style={{ color: cardNotice.ok ? "var(--hg-forest)" : "var(--hg-crimson)" }}
        >
          {cardNotice.text}
        </div>
      ) : null}

      {isAdmin ? (
        <div className="hg-ha-temp-row">
          {!compactMode && onAllowlistSwitch ? (
            <button
              type="button"
              className="hg-btn hg-btn-sm"
              disabled={busy || cardPending || !stepUpValid}
              onClick={() =>
                runEntityAction(
                  sw.entity_id,
                  sw.allowlisted ? "Removed allowlist" : "Allowlisted",
                  () => onAllowlistSwitch(sw.entity_id, !sw.allowlisted),
                )
              }
            >
              {sw.allowlisted ? "Remove Allowlist" : "Allowlist Switch"}
            </button>
          ) : null}
          {onControlSwitch ? (
            <>
              <button
                type="button"
                className="hg-btn hg-btn-primary hg-btn-sm"
                disabled={actionDisabled || isOn}
                onClick={() =>
                  runEntityAction(sw.entity_id, "Turned ON", () =>
                    onControlSwitch(sw.entity_id, "turn_on"),
                  )
                }
              >
                Turn ON
              </button>
              <button
                type="button"
                className="hg-btn hg-btn-sm"
                disabled={actionDisabled || !isOn}
                onClick={() =>
                  runEntityAction(sw.entity_id, "Turned OFF", () =>
                    onControlSwitch(sw.entity_id, "turn_off"),
                  )
                }
              >
                Turn OFF
              </button>
              <button
                type="button"
                className="hg-btn hg-btn-sm"
                disabled={actionDisabled}
                onClick={() =>
                  runEntityAction(sw.entity_id, "Toggled", () =>
                    onControlSwitch(sw.entity_id, "toggle"),
                  )
                }
              >
                Toggle
              </button>
            </>
          ) : null}
        </div>
      ) : null}
      {compactMode && onOpenDetails ? (
        <div className="hg-ha-card-footer">
          <span className="hg-small" style={{ opacity: 0.78 }}>
            {!sw.online
              ? "Offline — awaiting reconnection"
              : !sw.allowlisted && isAdmin
                ? stepUpValid
                  ? "Approval needed to control"
                  : "Confirm identity to enable"
                : sw.last_updated_utc
                  ? `Updated ${formatLocalTime(sw.last_updated_utc)}`
                  : "Live status"}
          </span>
          <div style={{ display: "flex", gap: "0.35rem", alignItems: "center" }}>
            {!sw.allowlisted && isAdmin && onAllowlistSwitch ? (
              <button
                type="button"
                className="hg-btn hg-btn-sm hg-btn-primary"
                disabled={busy || cardPending || !stepUpValid || authFailed}
                onClick={() =>
                  runEntityAction(sw.entity_id, "Control enabled", () =>
                    onAllowlistSwitch(sw.entity_id, true),
                  )
                }
              >
                Allow Control
              </button>
            ) : null}
            <button
              type="button"
              className="hg-btn hg-btn-sm hg-btn-ghost"
              onClick={() => onOpenDetails(sw.entity_id)}
            >
              Details
            </button>
          </div>
        </div>
      ) : null}
    </article>
  );
}

export function HomeAssistantSection({
  role,
  haIntegration,
  surfaceMode = "operations",
  stepUpValid = true,
  totpEnabled = false,
  busy,
  onConnect,
  onTestConnection,
  onSyncEntities,
  onDisconnect,
  onAllowlistSwitch,
  onControlSwitch,
  onAllowlistEntity,
  onAllowlistEntitiesBatch,
  onControlClimate,
  onControlLight,
  onControlLock,
  onAcknowledgeSafetyAlert,
  onSaveHaAutomation,
  onDeleteHaAutomation,
  onRunHaAutomation,
  onTriggerHaWorkflow,
  onStepUp,
}: HomeAssistantSectionProps) {
  const isAdmin = role === "ADMIN_PARENT";
  const status = haIntegration?.connection_status ?? "DISCONNECTED";
  const authFailed = status === "AUTH_FAILED";
  const entities = haIntegration?.discovered_entities ?? [];
  const relevantSensors = haIntegration?.relevant_sensors ?? [];
  const locks = haIntegration?.locks ?? [];
  const switches = haIntegration?.switches ?? [];
  const climates = haIntegration?.climates ?? [];
  const lights = haIntegration?.lights ?? [];
  const sensors = haIntegration?.sensors ?? [];
  const safetyAlerts = haIntegration?.safety_alerts ?? [];
  const automationRules = haIntegration?.automation_rules ?? [];
  const automationExecutions = haIntegration?.automation_executions ?? [];
  const weather = haIntegration?.weather ?? null;
  const rooms = haIntegration?.rooms ?? [];
  const env = haIntegration?.environment ?? null;
  const events = haIntegration?.recent_events ?? [];
  const lastEvent = haIntegration?.last_event_received ?? null;

  const [stepUpPassword, setStepUpPassword] = useState("");
  const [stepUpTotp, setStepUpTotp] = useState("");
  const [selectedRoom, setSelectedRoom] = useState<string>("ALL");
  const [selectedCategory, setSelectedCategory] = useState<HaCategoryFilter>("ALL");
  const [searchQuery, setSearchQuery] = useState("");
  const [availabilityFilter, setAvailabilityFilter] = useState<"ALL" | "ONLINE" | "UNAVAILABLE">("ALL");
  const [selectedDeviceEntityId, setSelectedDeviceEntityId] = useState<string | null>(null);
  const [pendingIds, setPendingIds] = useState<Record<string, boolean>>({});
  const [cardNotices, setCardNotices] = useState<Record<string, CardNotice>>({});
  const [workflowSummary, setWorkflowSummary] = useState<HaWorkflowSummaryView | null>(null);

  // Automation builder state
  const [ruleName, setRuleName] = useState("");
  const [ruleTrigger, setRuleTrigger] = useState<HaAutomationTriggerType>("ARRIVAL_CONFIRMED");
  const [ruleEntityId, setRuleEntityId] = useState("");
  const [ruleAction, setRuleAction] = useState("turn_on");
  const [ruleTemp, setRuleTemp] = useState<string>("23");
  const [ruleStartHhmm, setRuleStartHhmm] = useState("");
  const [ruleEndHhmm, setRuleEndHhmm] = useState("");
  const [ruleCooldown, setRuleCooldown] = useState<string>("300");
  const [ruleEnabled, setRuleEnabled] = useState(true);

  const controllableEntities = [
    ...climates.map((c) => ({ id: c.entity_id, label: `${c.friendly_name} (${c.room})`, domain: "climate" as const, room: c.room })),
    ...lights.map((l) => ({ id: l.entity_id, label: `${l.friendly_name} (${l.room})`, domain: "light" as const, room: l.room })),
    ...switches.map((s) => ({ id: s.entity_id, label: `${s.friendly_name} (${s.room})`, domain: "switch" as const, room: s.room })),
    ...locks.map((k) => ({ id: k.entity_id, label: `${k.friendly_name} (${k.room}, Lock Only)`, domain: "lock" as const, room: k.room })),
  ];
  const activeRuleEntityId =
    ruleEntityId && controllableEntities.some((e) => e.id === ruleEntityId)
      ? ruleEntityId
      : (controllableEntities[0]?.id ?? "");
  const activeRuleTarget = controllableEntities.find((e) => e.id === activeRuleEntityId) ?? null;

  const runEntityAction: RunEntityActionFn = (entityId, label, fn) => {
    setPendingIds((prev) => ({ ...prev, [entityId]: true }));
    Promise.resolve()
      .then(() => fn())
      .then((res) => {
        const ok = res !== false;
        setCardNotices((prev) => ({
          ...prev,
          [entityId]: {
            ok,
            text: ok
              ? `${label} synced with Home Assistant.`
              : `${label} was not verified — check status banner and device state.`,
          },
        }));
      })
      .catch((err: unknown) => {
        const msg = err instanceof Error ? err.message : "Action failed.";
        setCardNotices((prev) => ({ ...prev, [entityId]: { ok: false, text: msg } }));
      })
      .finally(() => {
        setPendingIds((prev) => ({ ...prev, [entityId]: false }));
      });
  };

  const allowEntityFn = onAllowlistEntity ?? onAllowlistSwitch;
  const byClimateId = new Map(climates.map((c) => [c.entity_id, c]));
  const bySwitchId = new Map(switches.map((s) => [s.entity_id, s]));
  const byLightId = new Map(lights.map((l) => [l.entity_id, l]));

  const unallowlistedNonLockIds = [
    ...climates.filter((c) => !c.allowlisted).map((c) => c.entity_id),
    ...lights.filter((l) => !l.allowlisted).map((l) => l.entity_id),
    ...switches.filter((s) => !s.allowlisted).map((s) => s.entity_id),
  ];

  const deviceRooms = rooms.filter(
    (r) =>
      r.climate_ids.length > 0 ||
      r.switch_ids.length > 0 ||
      r.light_ids.length > 0,
  );
  const visibleRooms =
    selectedRoom === "ALL" ? deviceRooms : deviceRooms.filter((r) => r.room === selectedRoom);

  const isMultiSectionMode =
    surfaceMode === "operations" || surfaceMode === "smart_home" || surfaceMode === "devices";
  const showSecurity =
    surfaceMode === "security" ||
    (isMultiSectionMode && (selectedCategory === "ALL" || selectedCategory === "SECURITY"));
  const showClimates =
    surfaceMode === "environment" ||
    (isMultiSectionMode && (selectedCategory === "ALL" || selectedCategory === "CLIMATE"));
  const showSwitches =
    isMultiSectionMode && (selectedCategory === "ALL" || selectedCategory === "SWITCH");
  const showLights =
    surfaceMode === "environment" ||
    (isMultiSectionMode && (selectedCategory === "ALL" || selectedCategory === "LIGHT"));
  const showSafety =
    surfaceMode === "safety" ||
    (isMultiSectionMode && (selectedCategory === "ALL" || selectedCategory === "SAFETY"));
  const showAutomations =
    surfaceMode === "automations" ||
    (isMultiSectionMode && (selectedCategory === "ALL" || selectedCategory === "AUTOMATIONS"));
  const showHealth =
    isMultiSectionMode && (selectedCategory === "ALL" || selectedCategory === "HEALTH");
  const showSensors =
    surfaceMode === "environment" ||
    (isMultiSectionMode && (selectedCategory === "ALL" || selectedCategory === "SENSORS"));

  const unavailableControlled = entities.filter(
    (e) => ["lock", "climate", "light", "switch"].includes(e.domain) && !e.available,
  );
  const activeAlertsCount = safetyAlerts.filter((a) => a.status === "ACTIVE").length;
  const enabledRulesCount = automationRules.filter((r) => r.enabled).length;
  const isSmartHomeSurface = surfaceMode !== "operations" && surfaceMode !== "integrations";
  const compactMode =
    surfaceMode === "smart_home" ||
    surfaceMode === "devices" ||
    surfaceMode === "security" ||
    surfaceMode === "environment";
  const pairedAcSwitchIds = new Set(
    climates
      .map((c) => c.paired_power_switch_id)
      .filter((id): id is string => Boolean(id)),
  );
  const normalizedQuery = searchQuery.trim().toLowerCase();
  const matchesFilters = (name: string, room: string | undefined, online: boolean): boolean => {
    if (availabilityFilter === "ONLINE" && !online) {
      return false;
    }
    if (availabilityFilter === "UNAVAILABLE" && online) {
      return false;
    }
    if (!normalizedQuery) {
      return true;
    }
    return (
      name.toLowerCase().includes(normalizedQuery) ||
      (room ?? "").toLowerCase().includes(normalizedQuery)
    );
  };
  const showOverview =
    !compactMode &&
    isMultiSectionMode &&
    (selectedCategory === "ALL" || selectedCategory === "OVERVIEW");
  const visibleLocks = locks.filter((l) => matchesFilters(l.friendly_name, l.room, l.online));
  const isInfrastructureSensor = (entityId: string): boolean => {
    const low = entityId.trim().toLowerCase();
    return (
      low.startsWith("backup.") ||
      low.startsWith("sun.") ||
      low.startsWith("update.") ||
      low.startsWith("sensor.backup_") ||
      low.startsWith("event.backup_") ||
      low.startsWith("sensor.sun_") ||
      low.startsWith("binary_sensor.sun_") ||
      low.startsWith("sensor.home_assistant_")
    );
  };
  const visibleSensors = sensors.filter(
    (s) =>
      !(compactMode && isInfrastructureSensor(s.entity_id)) &&
      matchesFilters(s.friendly_name, s.room, s.online),
  );
  const visibleDeviceSwitches = switches.filter((s) => {
    if (compactMode && selectedCategory !== "SWITCH" && pairedAcSwitchIds.has(s.entity_id)) {
      return false;
    }
    return matchesFilters(s.friendly_name, s.room, s.online);
  });
  const detailClimate = selectedDeviceEntityId ? byClimateId.get(selectedDeviceEntityId) ?? null : null;
  const detailLight = selectedDeviceEntityId ? byLightId.get(selectedDeviceEntityId) ?? null : null;
  const detailSwitch = selectedDeviceEntityId ? bySwitchId.get(selectedDeviceEntityId) ?? null : null;
  const detailLock = selectedDeviceEntityId
    ? locks.find((l) => l.entity_id === selectedDeviceEntityId) ?? null
    : null;
  const detailSensor = selectedDeviceEntityId
    ? sensors.find((s) => s.entity_id === selectedDeviceEntityId) ?? null
    : null;

  const bridgeSummaryBlock = (
    <>
      <div className="hg-grid-2" style={{ marginBottom: "1rem" }}>
        <div className="hg-exp-detail-box">
          <strong>Connection Summary</strong>
          <div className="hg-small" style={{ marginTop: "0.35rem" }}>
            <div>
              <strong>Instance URL:</strong>{" "}
              <code>{haIntegration?.instance_url ?? "Not configured"}</code>
              {haIntegration?.location_name ? ` · ${haIntegration.location_name}` : ""}
              {haIntegration?.ha_version ? ` · Core ${haIntegration.ha_version}` : ""}
            </div>
            <div>
              <strong>Available devices:</strong> {haIntegration?.available_device_count ?? 0} of{" "}
              {haIntegration?.total_entity_count ?? 0} discovered entities
            </div>
            <div>
              <strong>Last successful connection:</strong>{" "}
              {haIntegration?.last_successful_connection_utc
                ? formatLocalTime(haIntegration.last_successful_connection_utc)
                : "Never"}
            </div>
            <div>
              <strong>Last entity sync:</strong>{" "}
              {haIntegration?.last_sync_at_utc
                ? formatLocalTime(haIntegration.last_sync_at_utc)
                : "Not synced yet"}
            </div>
            {haIntegration && haIntegration.reconnect_attempts > 0 ? (
              <div>
                <strong>Reconnect attempts:</strong> {haIntegration.reconnect_attempts}
              </div>
            ) : null}
          </div>
        </div>

        <div className="hg-exp-detail-box">
          <strong>Last Event Received</strong>
          {lastEvent ? (
            <div className="hg-small" style={{ marginTop: "0.35rem" }}>
              <div>
                <strong>{lastEvent.event_type}</strong> · {lastEvent.friendly_name} (
                <code>{lastEvent.entity_id}</code>)
              </div>
              <div>
                State: {lastEvent.previous_state ? `${lastEvent.previous_state} → ` : ""}
                <strong>{lastEvent.current_state}</strong> ·{" "}
                {formatLocalTime(lastEvent.occurred_at_utc)}
              </div>
              <div>Source: {lastEvent.source} · Safety actions require parent verification</div>
            </div>
          ) : (
            <p className="hg-small" style={{ marginTop: "0.35rem" }}>
              No Home Assistant state_changed events received yet.
            </p>
          )}
        </div>
      </div>

      {isAdmin ? (
        <div className="hg-row-actions" style={{ marginBottom: "1rem", flexWrap: "wrap" }}>
          <button
            type="button"
            className="hg-btn hg-btn-primary hg-btn-sm"
            disabled={busy || !haIntegration?.configured}
            onClick={() => void onConnect()}
          >
            Connect
          </button>
          <button
            type="button"
            className="hg-btn hg-btn-sm"
            disabled={busy || !haIntegration?.configured}
            onClick={() => void onTestConnection()}
          >
            Test connection
          </button>
          <button
            type="button"
            className="hg-btn hg-btn-sm"
            disabled={busy || !haIntegration?.configured}
            onClick={() => void onSyncEntities()}
          >
            Synchronize entities
          </button>
          <button
            type="button"
            className="hg-btn hg-btn-ghost hg-btn-sm"
            disabled={busy || status === "DISCONNECTED"}
            onClick={() => void onDisconnect()}
          >
            Disconnect
          </button>
          <span className={`hg-badge ${stepUpValid ? "hg-badge-ok" : "hg-badge-warn"}`}>
            {stepUpValid ? "Step-Up Active" : "Step-Up Required for Control"}
          </span>
        </div>
      ) : null}
    </>
  );

  return (
    <section
      className={isSmartHomeSurface ? "hg-stack" : "hg-card"}
      aria-label="Home Assistant live integration"
    >
      {!isSmartHomeSurface ? (
        <div className="hg-card-header">
          <div>
            <p className="hg-eyebrow">Home Assistant REST &amp; WebSocket Bridge</p>
            <h2 className="hg-card-title">Home Assistant instance &amp; live sensor telemetry</h2>
            <p className="hg-small" style={{ marginTop: "0.25rem" }}>
              Instance URL:{" "}
              <code>
                {haIntegration?.instance_url ?? "Not configured (set HOMEGUARD_HA_BASE_URL)"}
              </code>
              {haIntegration?.location_name ? ` · ${haIntegration.location_name}` : ""}
              {haIntegration?.ha_version ? ` · Core ${haIntegration.ha_version}` : ""}
              {haIntegration?.meross_entity_id ? (
                <>
                  {" "}
                  · Meross target: <code>{haIntegration.meross_entity_id}</code>
                </>
              ) : null}
            </p>
          </div>
          <div className="hg-row-actions">
            <span className={haStatusBadgeClass(status)}>{status}</span>
            <span className="hg-badge">
              {haIntegration?.ws_active ? "WebSocket Live" : "WebSocket Idle"}
            </span>
            {busy ? <span className="hg-badge hg-badge-warn">Syncing…</span> : null}
          </div>
        </div>
      ) : null}

      {!isSmartHomeSurface ? bridgeSummaryBlock : null}

      {haIntegration?.last_error_detail || haIntegration?.last_error_code ? (
        <div className="hg-alert-banner hg-alert-banner-warn" role="alert" style={{ marginBottom: "1rem" }}>
          <div>
            <strong>
              Connection error ({haIntegration.last_error_code ?? "HA_ERROR"}):
            </strong>{" "}
            {haIntegration.last_error_detail ?? "Verify HOMEGUARD_HA_BASE_URL and HOMEGUARD_HA_TOKEN."}
          </div>
        </div>
      ) : null}

      {isAdmin && !stepUpValid && onStepUp ? (
        <form
          className="hg-exp-detail-box"
          style={{ marginBottom: "1rem" }}
          onSubmit={(e) => {
            e.preventDefault();
            void onStepUp(stepUpPassword, stepUpTotp);
            setStepUpPassword("");
            setStepUpTotp("");
          }}
        >
          <div className="hg-form-grid">
            <input
              className="hg-input"
              type="password"
              aria-label="Home Assistant step-up password"
              placeholder="Confirm parent password to authorize device control"
              value={stepUpPassword}
              onChange={(e) => setStepUpPassword(e.target.value)}
              required
            />
            {totpEnabled ? (
              <input
                className="hg-input"
                aria-label="Home Assistant step-up TOTP"
                placeholder="6-digit authenticator code"
                value={stepUpTotp}
                onChange={(e) => setStepUpTotp(e.target.value)}
                required
              />
            ) : null}
          </div>
          <div className="hg-row-actions" style={{ marginTop: "0.45rem" }}>
            <button type="submit" className="hg-btn hg-btn-primary hg-btn-sm" disabled={busy}>
              Verify Identity
            </button>
          </div>
        </form>
      ) : null}

      {/* Purpose, Search, Availability & Category Filters */}
      {isMultiSectionMode ? (
        <>
          {compactMode ? (
            <div className="hg-ha-search-row" aria-label="Search and availability filter">
              <input
                type="search"
                className="hg-input hg-input-sm hg-ha-search-input"
                aria-label="Search devices or rooms"
                placeholder="Search devices or rooms…"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
              />
              {(["ALL", "ONLINE", "UNAVAILABLE"] as const).map((st) => (
                <button
                  key={st}
                  type="button"
                  className={`hg-btn hg-btn-sm ${availabilityFilter === st ? "hg-btn-primary" : "hg-btn-ghost"}`}
                  onClick={() => setAvailabilityFilter(st)}
                >
                  {st === "ALL" ? "All Status" : st === "ONLINE" ? "Online" : `Unavailable (${unavailableControlled.length})`}
                </button>
              ))}
            </div>
          ) : null}
          <div className="hg-ha-filter-bar">
          {isAdmin && unallowlistedNonLockIds.length > 0 && onAllowlistEntitiesBatch ? (
            <button
              type="button"
              className="hg-btn hg-btn-sm hg-btn-primary"
              disabled={busy || !stepUpValid || authFailed}
              onClick={() =>
                runEntityAction(
                  "__batch_allowlist__",
                  `Enabled ${unallowlistedNonLockIds.length} climate, light & plug controls`,
                  () => onAllowlistEntitiesBatch(unallowlistedNonLockIds, true),
                )
              }
            >
              Enable all climate, light &amp; plug controls ({unallowlistedNonLockIds.length})
            </button>
          ) : null}
          {(
            [
              ["ALL", "All Categories"],
              ["OVERVIEW", "Overview"],
              ["SECURITY", `Security & Entry (${locks.length})`],
              ["CLIMATE", `ACs (${climates.length})`],
              ["SWITCH", `Plugs & Switches (${switches.length})`],
              ["LIGHT", `Lights (${lights.length})`],
              ["SAFETY", `Safety (${activeAlertsCount})`],
              ["AUTOMATIONS", `Automations (${enabledRulesCount}/${automationRules.length})`],
              ["HEALTH", `Device Health`],
              ["SENSORS", `Sensors (${sensors.length})`],
            ] as Array<[HaCategoryFilter, string]>
          ).map(([catKey, label]) => (
            <button
              key={catKey}
              type="button"
              className={`hg-btn hg-btn-sm ${selectedCategory === catKey ? "hg-btn-primary" : "hg-btn-ghost"}`}
              onClick={() => setSelectedCategory(catKey)}
            >
              {label}
            </button>
          ))}
          {deviceRooms.length > 0 ? (
            <>
              <span className="hg-small" style={{ marginLeft: "0.35rem" }}>
                Room:
              </span>
              <button
                type="button"
                className={`hg-btn hg-btn-sm ${selectedRoom === "ALL" ? "hg-btn-primary" : "hg-btn-ghost"}`}
                onClick={() => setSelectedRoom("ALL")}
              >
                All ({deviceRooms.length})
              </button>
              {deviceRooms.map((rm) => (
                <button
                  key={rm.room}
                  type="button"
                  className={`hg-btn hg-btn-sm ${selectedRoom === rm.room ? "hg-btn-primary" : "hg-btn-ghost"}`}
                  onClick={() => setSelectedRoom(rm.room)}
                >
                  {rm.room}
                </button>
              ))}
            </>
          ) : null}
        </div>
        </>
      ) : surfaceMode === "environment" && deviceRooms.length > 0 ? (
        <div className="hg-ha-filter-bar">
          <span className="hg-small">Room:</span>
          <button
            type="button"
            className={`hg-btn hg-btn-sm ${selectedRoom === "ALL" ? "hg-btn-primary" : "hg-btn-ghost"}`}
            onClick={() => setSelectedRoom("ALL")}
          >
            All ({deviceRooms.length})
          </button>
          {deviceRooms.map((rm) => (
            <button
              key={rm.room}
              type="button"
              className={`hg-btn hg-btn-sm ${selectedRoom === rm.room ? "hg-btn-primary" : "hg-btn-ghost"}`}
              onClick={() => setSelectedRoom(rm.room)}
            >
              {rm.room}
            </button>
          ))}
        </div>
      ) : null}

      {/* 1. Household Overview */}
      {showOverview ? (
        <div className="hg-exp-detail-box" style={{ marginBottom: "1rem" }} aria-label="Household Overview">
          <strong>Household Overview</strong>
          <div className="hg-grid-2" style={{ marginTop: "0.45rem" }}>
            <div className="hg-small">
              <div>
                <strong>Entry Security:</strong>{" "}
                {locks.length > 0
                  ? locks
                      .map(
                        (l) =>
                          `${l.friendly_name}: ${l.online ? l.state.toUpperCase() : "UNAVAILABLE"} (Door: ${l.door_state ?? "unknown"})`,
                      )
                      .join(" · ")
                  : "No lock discovered"}
              </div>
              <div>
                <strong>Active Safety Alerts:</strong>{" "}
                <span className={activeAlertsCount > 0 ? "hg-badge hg-badge-warn" : "hg-badge hg-badge-ok"}>
                  {activeAlertsCount > 0 ? `${activeAlertsCount} Active` : "All Clear"}
                </span>
                {" · "}
                <strong>Unavailable Devices:</strong> {unavailableControlled.length}
              </div>
            </div>
            <div className="hg-small">
              <div>
                <strong>Room Climate Summary:</strong>{" "}
                {climates.length > 0
                  ? climates
                      .map(
                        (c) =>
                          `${c.room}: ${c.online ? c.state.toUpperCase() : "OFFLINE"}${
                            c.current_temperature !== null ? ` (${c.current_temperature}°C)` : ""
                          }`,
                      )
                      .join(" · ")
                  : "No climate devices"}
              </div>
              <div>
                <strong>Parent Automations:</strong> {enabledRulesCount} enabled / {automationRules.length} saved
                {weather && ["rainy", "pouring", "snowy", "lightning-rainy"].includes(weather.state.toLowerCase())
                  ? ` · Weather Advisory: ${weather.state} (${weather.temperature ?? "—"}°C)`
                  : ""}
              </div>
            </div>
          </div>
        </div>
      ) : null}

      {/* 2. Front Door (SwitchBot Lock Ultra + Door Contact + Keypad Vision + BT Proxy) */}
      {showSecurity ? (
        visibleLocks.length > 0 ? (
          <div className="hg-exp-detail-box" style={{ marginBottom: "1rem" }} aria-label="Front Door security and entry">
            <strong>Front Door — Lock, Door Contact, Keypad &amp; Bluetooth Proxy ({visibleLocks.length})</strong>
            <div className="hg-ha-device-grid" style={{ marginTop: "0.55rem" }}>
              {visibleLocks.map((lk) => (
                <HaLockCard
                  key={lk.entity_id}
                  lk={lk}
                  isAdmin={isAdmin}
                  busy={busy}
                  cardPending={Boolean(pendingIds[lk.entity_id])}
                  cardNotice={cardNotices[lk.entity_id]}
                  stepUpValid={stepUpValid}
                  authFailed={authFailed}
                  compactMode={compactMode}
                  onOpenDetails={setSelectedDeviceEntityId}
                  onAllowlistEntity={allowEntityFn}
                  onControlLock={onControlLock}
                  runEntityAction={runEntityAction}
                />
              ))}
            </div>
            {visibleLocks[0] ? (
              <div className="hg-sensor-grid" style={{ marginTop: "0.65rem" }}>
                <div className={`hg-sensor-tile ${visibleLocks[0].online ? "" : "hg-sensor-tile-offline"}`}>
                  <span className="hg-small" style={{ opacity: 0.78 }}>Front Door</span>
                  <strong style={{ fontSize: "0.9rem" }}>Door Contact Sensor</strong>
                  <span className={`hg-badge ${visibleLocks[0].door_state === "closed" ? "hg-badge-ok" : "hg-badge-warn"}`}>
                    {visibleLocks[0].door_state ? visibleLocks[0].door_state.toUpperCase() : "UNKNOWN"}
                  </span>
                </div>
                <div className="hg-sensor-tile">
                  <span className="hg-small" style={{ opacity: 0.78 }}>Front Door</span>
                  <strong style={{ fontSize: "0.9rem" }}>Keypad Vision</strong>
                  <span className={`hg-badge ${visibleLocks[0].keypad_duress_alarm || visibleLocks[0].keypad_tamper || visibleLocks[0].keypad_lockout_alarm ? "hg-badge-warn" : "hg-badge-ok"}`}>
                    {visibleLocks[0].keypad_duress_alarm || visibleLocks[0].keypad_tamper || visibleLocks[0].keypad_lockout_alarm
                      ? "Alert Active"
                      : visibleLocks[0].keypad_battery_pct !== null
                        ? `Ready · ${visibleLocks[0].keypad_battery_pct}%`
                        : "Ready"}
                  </span>
                </div>
                <div className="hg-sensor-tile">
                  <span className="hg-small" style={{ opacity: 0.78 }}>Front Door</span>
                  <strong style={{ fontSize: "0.9rem" }}>ESP32 Bluetooth Proxy</strong>
                  <span className={`hg-badge ${visibleLocks[0].bt_proxy_entities.length > 0 ? "hg-badge-ok" : "hg-badge-warn"}`}>
                    {visibleLocks[0].bt_proxy_entities.length > 0
                      ? `Active (${visibleLocks[0].bt_proxy_entities.length} diag)`
                      : "Not detected"}
                  </span>
                </div>
              </div>
            ) : null}
          </div>
        ) : surfaceMode === "security" ? (
          <div className="hg-exp-detail-box" style={{ marginBottom: "1rem" }} aria-label="Security and Entry">
            <strong>Front Door</strong>
            <p className="hg-small" style={{ marginTop: "0.35rem" }}>
              No physical lock or entry sensor has been synchronized from Home Assistant yet.
              Connect and synchronize Home Assistant under <strong>Settings → Integrations</strong>.
            </p>
          </div>
        ) : null
      ) : null}

      {surfaceMode === "environment" &&
      climates.length === 0 &&
      lights.length === 0 &&
      sensors.length === 0 ? (
        <div className="hg-exp-detail-box" style={{ marginBottom: "1rem" }} aria-label="Environment empty state">
          <strong>Environment</strong>
          <p className="hg-small" style={{ marginTop: "0.35rem" }}>
            No air conditioners, lights, or climate sensors have been synchronized yet. Connect
            and synchronize Home Assistant under <strong>Settings → Integrations</strong>.
          </p>
        </div>
      ) : null}

      {/* 4. Safety Monitoring */}
      {showSafety ? (
        <div className="hg-exp-detail-box" style={{ marginBottom: "1rem" }} aria-label="Safety Monitoring">
          <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem" }}>
            <strong>Safety Monitoring ({safetyAlerts.length})</strong>
            <span className="hg-small">
              Evaluated from real sensors only; HOMEGUARD does not replace certified smoke, CO, or alarm hardware.
            </span>
          </div>
          {safetyAlerts.length === 0 ? (
            <p className="hg-small" style={{ marginTop: "0.35rem" }}>
              No active safety, tamper, alarm, or temperature alerts across discovered Home Assistant sensors.
            </p>
          ) : (
            <ul className="hg-clean-list" style={{ marginTop: "0.5rem" }}>
              {safetyAlerts.map((al: HomeAssistantSafetyAlertView) => (
                <li
                  key={al.alert_key}
                  className="hg-list-item"
                  style={{ display: "flex", justifyContent: "space-between", gap: "0.6rem", flexWrap: "wrap" }}
                >
                  <div className="hg-small">
                    <span
                      className={`hg-badge ${
                        al.severity === "CRITICAL" || al.severity === "HIGH"
                          ? "hg-badge-danger"
                          : al.severity === "WARNING"
                            ? "hg-badge-warn"
                            : "hg-badge"
                      }`}
                    >
                      {al.severity}
                    </span>{" "}
                    <strong>{al.alert_code}</strong> · {al.friendly_name} ({al.room})
                    <div>
                      {al.detail} <em>Recommended: {al.recommended_action}</em>
                    </div>
                  </div>
                  <div className="hg-row-actions">
                    <span className={`hg-badge ${al.status === "ACKNOWLEDGED" ? "hg-badge-ok" : "hg-badge-warn"}`}>
                      {al.status}
                    </span>
                    {isAdmin && al.status === "ACTIVE" && onAcknowledgeSafetyAlert ? (
                      <button
                        type="button"
                        className="hg-btn hg-btn-sm"
                        disabled={busy || Boolean(pendingIds[al.alert_key])}
                        onClick={() =>
                          runEntityAction(al.alert_key, "Alert acknowledged", () =>
                            onAcknowledgeSafetyAlert(al.alert_key),
                          )
                        }
                      >
                        Acknowledge
                      </button>
                    ) : null}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      ) : null}

      {/* 5. Household Automations & Workflows */}
      {showAutomations ? (
        <div className="hg-exp-detail-box" style={{ marginBottom: "1rem" }} aria-label="Household Automations">
          <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem" }}>
            <strong>Household Workflows &amp; Parent Automation Builder</strong>
            {isAdmin && onTriggerHaWorkflow ? (
              <div className="hg-row-actions" style={{ flexWrap: "wrap" }}>
                {(
                  [
                    ["ARRIVAL_CONFIRMED", "Run Arrival Routine"],
                    ["BEDTIME", "Run Bedtime Routine"],
                    ["DEPARTURE", "Run Departure Check"],
                  ] as Array<[HaAutomationTriggerType, string]>
                ).map(([trig, lbl]) => (
                  <button
                    key={trig}
                    type="button"
                    className="hg-btn hg-btn-sm"
                    disabled={busy || !stepUpValid}
                    onClick={() =>
                      runEntityAction(`wf-${trig}`, lbl, async () => {
                        const res = await onTriggerHaWorkflow(trig);
                        if (res && typeof res === "object" && "all_locks_secured" in res) {
                          setWorkflowSummary(res);
                        }
                      })
                    }
                  >
                    {lbl}
                  </button>
                ))}
              </div>
            ) : null}
          </div>

          {workflowSummary ? (
            <div className="hg-exp-detail-box" style={{ marginTop: "0.55rem" }}>
              <strong>Departure &amp; Household Readiness Check</strong>
              <div className="hg-small" style={{ marginTop: "0.25rem" }}>
                <div>
                  <strong>All locks secured:</strong> {workflowSummary.all_locks_secured ? "Yes" : "No"}
                  {workflowSummary.unlocked_locks.length > 0
                    ? ` (Unlocked: ${workflowSummary.unlocked_locks.join(", ")})`
                    : ""}
                  {workflowSummary.open_doors.length > 0
                    ? ` · Open doors: ${workflowSummary.open_doors.join(", ")}`
                    : ""}
                </div>
                <div>
                  <strong>Active ACs:</strong>{" "}
                  {workflowSummary.active_climates.length > 0
                    ? workflowSummary.active_climates.join(", ")
                    : "None running"}{" "}
                  · <strong>Lights On:</strong>{" "}
                  {workflowSummary.active_lights.length > 0
                    ? workflowSummary.active_lights.join(", ")
                    : "None on"}
                </div>
                {workflowSummary.pending_routine_tasks.length > 0 ? (
                  <div>
                    <strong>Pending routine tasks:</strong> {workflowSummary.pending_routine_tasks.join(", ")}
                  </div>
                ) : null}
                {workflowSummary.weather_advisory ? <div>{workflowSummary.weather_advisory}</div> : null}
              </div>
            </div>
          ) : null}

          {isAdmin && onSaveHaAutomation && controllableEntities.length > 0 ? (
            <form
              style={{ marginTop: "0.65rem" }}
              onSubmit={(e) => {
                e.preventDefault();
                if (!activeRuleTarget || !ruleName.trim()) {
                  return;
                }
                const params: Record<string, unknown> = {};
                if (activeRuleTarget.domain === "climate" && ruleAction === "set_temperature") {
                  params.temperature = Number(ruleTemp || 23);
                }
                const cond: Record<string, unknown> = {};
                if (ruleStartHhmm.trim() && ruleEndHhmm.trim()) {
                  cond.start_hhmm = ruleStartHhmm.trim();
                  cond.end_hhmm = ruleEndHhmm.trim();
                }
                runEntityAction("ha-rule-builder", "Saved automation rule", async () => {
                  await onSaveHaAutomation({
                    name: ruleName.trim(),
                    purpose: ruleTrigger,
                    trigger_type: ruleTrigger,
                    target_entity_id: activeRuleTarget.id,
                    target_room: activeRuleTarget.room ?? "Home",
                    action_domain: activeRuleTarget.domain,
                    action_name: activeRuleTarget.domain === "lock" ? "lock" : ruleAction,
                    action_params: params,
                    conditions: cond,
                    enabled: ruleEnabled,
                    cooldown_seconds: Math.max(30, Number(ruleCooldown) || 300),
                  });
                  setRuleName("");
                });
              }}
            >
              <div className="hg-form-grid">
                <input
                  className="hg-input hg-input-sm"
                  aria-label="Automation rule name"
                  placeholder="Rule name (e.g. Arrival Piano Room 23°C)"
                  value={ruleName}
                  disabled={busy || !stepUpValid}
                  onChange={(e) => setRuleName(e.target.value)}
                  required
                />
                <select
                  className="hg-input hg-input-sm"
                  aria-label="Automation trigger"
                  value={ruleTrigger}
                  disabled={busy || !stepUpValid}
                  onChange={(e) => setRuleTrigger(e.target.value as HaAutomationTriggerType)}
                >
                  <option value="ARRIVAL_CONFIRMED">Trigger: Parent-Confirmed Arrival</option>
                  <option value="BEDTIME">Trigger: Bedtime Routine</option>
                  <option value="DEPARTURE">Trigger: Household Departure</option>
                  <option value="ROOM_TEMP_HIGH">Trigger: Room Temperature High</option>
                  <option value="ROOM_TEMP_LOW">Trigger: Room Temperature Low</option>
                  <option value="SCHEDULED">Trigger: Scheduled Window</option>
                </select>
                <select
                  className="hg-input hg-input-sm"
                  aria-label="Automation target entity"
                  value={activeRuleEntityId}
                  disabled={busy || !stepUpValid}
                  onChange={(e) => setRuleEntityId(e.target.value)}
                >
                  {controllableEntities.map((ent) => (
                    <option key={ent.id} value={ent.id}>
                      {ent.label}
                    </option>
                  ))}
                </select>
                <select
                  className="hg-input hg-input-sm"
                  aria-label="Automation action"
                  value={activeRuleTarget?.domain === "lock" ? "lock" : ruleAction}
                  disabled={busy || !stepUpValid}
                  onChange={(e) => setRuleAction(e.target.value)}
                >
                  {activeRuleTarget?.domain === "lock" ? (
                    <option value="lock">lock (Lock only — never auto-unlock)</option>
                  ) : (
                    <>
                      <option value="turn_on">turn_on</option>
                      <option value="turn_off">turn_off</option>
                      {activeRuleTarget?.domain === "climate" ? (
                        <option value="set_temperature">set_temperature</option>
                      ) : null}
                    </>
                  )}
                </select>
                {activeRuleTarget?.domain === "climate" && ruleAction === "set_temperature" ? (
                  <input
                    className="hg-input hg-input-sm"
                    type="number"
                    min={16}
                    max={30}
                    step={0.5}
                    aria-label="Automation target temperature"
                    value={ruleTemp}
                    onChange={(e) => setRuleTemp(e.target.value)}
                  />
                ) : null}
                <input
                  className="hg-input hg-input-sm"
                  aria-label="Schedule start HH:MM"
                  placeholder="Start HH:MM (opt)"
                  value={ruleStartHhmm}
                  onChange={(e) => setRuleStartHhmm(e.target.value)}
                />
                <input
                  className="hg-input hg-input-sm"
                  aria-label="Schedule end HH:MM"
                  placeholder="End HH:MM (opt)"
                  value={ruleEndHhmm}
                  onChange={(e) => setRuleEndHhmm(e.target.value)}
                />
                <input
                  className="hg-input hg-input-sm"
                  type="number"
                  min={30}
                  max={86400}
                  aria-label="Cooldown seconds"
                  value={ruleCooldown}
                  onChange={(e) => setRuleCooldown(e.target.value)}
                />
              </div>
              <div className="hg-row-actions" style={{ marginTop: "0.45rem" }}>
                <label className="hg-small" style={{ display: "inline-flex", gap: "0.35rem", alignItems: "center" }}>
                  <input
                    type="checkbox"
                    checked={ruleEnabled}
                    onChange={(e) => setRuleEnabled(e.target.checked)}
                  />
                  <span>Enabled immediately</span>
                </label>
                <button
                  type="submit"
                  className="hg-btn hg-btn-sm hg-btn-primary"
                  disabled={busy || !stepUpValid}
                >
                  Save HA Automation
                </button>
              </div>
            </form>
          ) : null}

          {automationRules.length > 0 ? (
            <ul className="hg-clean-list" style={{ marginTop: "0.6rem" }}>
              {automationRules.map((r: HaAutomationRuleView) => (
                <li
                  key={r.id}
                  className="hg-list-item"
                  style={{ display: "flex", justifyContent: "space-between", gap: "0.5rem", flexWrap: "wrap" }}
                >
                  <div className="hg-small">
                    <strong>{r.name}</strong> ({r.trigger_type} → {r.action_domain}.{r.action_name} on{" "}
                    <code>{r.target_entity_id}</code>)
                    <div>
                      Cooldown: {r.cooldown_seconds}s · Last outcome:{" "}
                      <strong>{r.last_outcome ?? "Not yet run"}</strong>
                      {r.last_error_detail ? ` (${r.last_error_detail})` : ""}
                    </div>
                  </div>
                  {isAdmin ? (
                    <div className="hg-row-actions">
                      <span className={`hg-badge ${r.enabled ? "hg-badge-ok" : "hg-badge-neutral"}`}>
                        {r.enabled ? "Enabled" : "Disabled"}
                      </span>
                      {onSaveHaAutomation ? (
                        <button
                          type="button"
                          className="hg-btn hg-btn-sm"
                          disabled={busy || !stepUpValid}
                          onClick={() =>
                            runEntityAction(r.id, r.enabled ? "Rule disabled" : "Rule enabled", () =>
                              onSaveHaAutomation({
                                rule_id: r.id,
                                name: r.name,
                                purpose: r.purpose,
                                trigger_type: r.trigger_type,
                                target_entity_id: r.target_entity_id,
                                target_room: r.target_room,
                                action_domain: r.action_domain === "notification" ? "switch" : r.action_domain,
                                action_name: r.action_name,
                                action_params: r.action_params,
                                conditions: r.conditions,
                                enabled: !r.enabled,
                                cooldown_seconds: r.cooldown_seconds,
                              }),
                            )
                          }
                        >
                          {r.enabled ? "Disable" : "Enable"}
                        </button>
                      ) : null}
                      {onRunHaAutomation ? (
                        <button
                          type="button"
                          className="hg-btn hg-btn-sm"
                          disabled={busy || !stepUpValid}
                          onClick={() =>
                            runEntityAction(r.id, `Executed ${r.name}`, () => onRunHaAutomation(r.id))
                          }
                        >
                          Run Now
                        </button>
                      ) : null}
                      {onDeleteHaAutomation ? (
                        <button
                          type="button"
                          className="hg-btn hg-btn-sm hg-btn-ghost"
                          disabled={busy || !stepUpValid}
                          onClick={() =>
                            runEntityAction(r.id, `Deleted ${r.name}`, () => onDeleteHaAutomation(r.id))
                          }
                        >
                          Delete
                        </button>
                      ) : null}
                    </div>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : (
            <p className="hg-small" style={{ marginTop: "0.45rem" }}>
              No HA workflow automation rules configured yet. Use the builder above to add parent-approved rules.
            </p>
          )}

          {automationExecutions.length > 0 ? (
            <div style={{ marginTop: "0.6rem" }}>
              <strong className="hg-small">Recent Verification History</strong>
              <ul className="hg-clean-list" style={{ marginTop: "0.3rem", maxHeight: "180px", overflowY: "auto" }}>
                {automationExecutions.slice(0, 8).map((ex) => (
                  <li key={ex.id} className="hg-small" style={{ marginBottom: "0.2rem" }}>
                    <span className={`hg-badge ${ex.verified ? "hg-badge-ok" : "hg-badge-warn"}`}>
                      {ex.verification_stage}
                    </span>{" "}
                    <code>{ex.target_entity_id}</code> ({ex.action_domain}.{ex.action_name}) · {ex.detail} ·{" "}
                    {formatLocalTime(ex.executed_at_utc)}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </div>
      ) : null}

      {/* 6. Device Health & Availability */}
      {showHealth ? (
        <div className="hg-exp-detail-box" style={{ marginBottom: "1rem" }} aria-label="Device Health">
          <strong>Device Health &amp; Availability Summary</strong>
          <div className="hg-small" style={{ marginTop: "0.35rem" }}>
            <strong>Connection:</strong> {status} ·{" "}
            <strong>Operational Entities:</strong> {haIntegration?.available_device_count ?? 0}/
            {haIntegration?.total_entity_count ?? 0} ·{" "}
            <strong>Temporarily Unavailable Controlled Devices:</strong>{" "}
            {unavailableControlled.length > 0
              ? unavailableControlled.map((u) => `${u.friendly_name} (${u.entity_id})`).join(", ")
              : "None"}
          </div>
        </div>
      ) : null}

      {/* Weather & Whole-Home Energy Summary */}
      {showSensors && (env || weather) ? (
        <div className="hg-exp-detail-box" style={{ marginBottom: "1rem" }}>
          <strong>Weather, Environment &amp; Energy Telemetry</strong>
          <div className="hg-grid-2" style={{ marginTop: "0.45rem" }}>
            <div className="hg-small">
              {env ? (
                <>
                  <div>
                    <strong>Estimated AC Power:</strong> {env.total_power_kw.toFixed(2)} kW ·{" "}
                    <strong>Today Energy:</strong> {env.total_energy_kwh_today.toFixed(2)} kWh
                  </div>
                  {!compactMode ? (
                    <div>
                      <strong>Meross Wi-Fi Signal:</strong>{" "}
                      {env.meross_signal_strength_pct !== null
                        ? `${env.meross_signal_strength_pct}%`
                        : "Unknown"}
                      {" · "}
                      <strong>HA Backup:</strong> {env.backup_manager_state ?? "unknown"}
                    </div>
                  ) : env.meross_signal_strength_pct !== null ? (
                    <div>
                      <strong>Meross Wi-Fi Signal:</strong> {env.meross_signal_strength_pct}%
                    </div>
                  ) : null}
                </>
              ) : null}
            </div>
            <div className="hg-small">
              {weather ? (
                <>
                  <div>
                    <strong>{weather.friendly_name}:</strong> {weather.state} (
                    {weather.temperature ?? "—"}
                    {weather.temperature_unit}, {weather.humidity_pct ?? "—"}% humidity)
                  </div>
                  <div>
                    Wind: {weather.wind_speed ?? "—"} {weather.wind_speed_unit} · Pressure:{" "}
                    {weather.pressure ?? "—"} {weather.pressure_unit}
                    {weather.uv_index !== null ? ` · UV ${weather.uv_index}` : ""}
                  </div>
                </>
              ) : env ? (
                <div>
                  <strong>Local Weather:</strong>{" "}
                  {env.weather_state
                    ? `${env.weather_state} (${env.weather_temperature_c ?? "—"}°C, ${env.weather_humidity_pct ?? "—"}% humidity)`
                    : "Unavailable"}
                </div>
              ) : null}
            </div>
          </div>
          {weather && weather.daily_forecast.length > 0 ? (
            <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", marginTop: "0.55rem" }}>
              {weather.daily_forecast.slice(0, 5).map((fc, idx) => (
                <span key={String(fc.datetime ?? idx)} className="hg-badge">
                  {String(fc.datetime ?? "").slice(5, 10)}: {String(fc.condition ?? "")}{" "}
                  {fc.templow !== undefined ? `${String(fc.templow)}–` : ""}
                  {String(fc.temperature ?? "")}°C
                </span>
              ))}
            </div>
          ) : null}
        </div>
      ) : null}

      {/* Room-Organized Control Sections */}
      {(showClimates || showSwitches || showLights) && visibleRooms.length > 0 ? (
        <div className="hg-stack" style={{ marginBottom: "1rem" }}>
          {visibleRooms.map((rm) => {
            const roomClimates = showClimates
              ? rm.climate_ids
                  .map((id) => byClimateId.get(id))
                  .filter((x): x is HomeAssistantClimateDeviceView => Boolean(x))
                  .filter((cl) => matchesFilters(cl.friendly_name, cl.room ?? rm.room, cl.online))
              : [];
            const roomSwitches = showSwitches
              ? rm.switch_ids
                  .map((id) => bySwitchId.get(id))
                  .filter((x): x is HomeAssistantSwitchDeviceView => Boolean(x))
                  .filter((sw) => {
                    if (compactMode && selectedCategory !== "SWITCH" && pairedAcSwitchIds.has(sw.entity_id)) {
                      return false;
                    }
                    return matchesFilters(sw.friendly_name, sw.room ?? rm.room, sw.online);
                  })
              : [];
            const roomLights = showLights
              ? rm.light_ids
                  .map((id) => byLightId.get(id))
                  .filter((x): x is HomeAssistantLightDeviceView => Boolean(x))
                  .filter((lt) => matchesFilters(lt.friendly_name, lt.room ?? rm.room, lt.online))
              : [];
            if (
              roomClimates.length === 0 &&
              roomSwitches.length === 0 &&
              roomLights.length === 0
            ) {
              return null;
            }
            return (
              <div key={rm.room} className="hg-ha-room-card">
                <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem" }}>
                  <strong>Room: {rm.room}</strong>
                  <div className="hg-small">
                    {rm.temperature_c !== null ? `Inside: ${rm.temperature_c}°C · ` : ""}
                    {rm.humidity_pct !== null ? `Humidity: ${rm.humidity_pct}% · ` : ""}
                    {rm.power_kw !== null ? `Power: ${rm.power_kw} kW · ` : ""}
                    {rm.energy_kwh_today !== null ? `Today: ${rm.energy_kwh_today} kWh` : ""}
                  </div>
                </div>
                <div className="hg-ha-device-grid">
                  {roomClimates.map((cl) => (
                    <HaClimateCard
                      key={cl.entity_id}
                      cl={cl}
                      isAdmin={isAdmin}
                      busy={busy}
                      cardPending={Boolean(pendingIds[cl.entity_id])}
                      cardNotice={cardNotices[cl.entity_id]}
                      stepUpValid={stepUpValid}
                      authFailed={authFailed}
                      compactMode={compactMode}
                      onOpenDetails={setSelectedDeviceEntityId}
                      onAllowlistEntity={allowEntityFn}
                      onControlClimate={onControlClimate}
                      runEntityAction={runEntityAction}
                    />
                  ))}
                  {roomSwitches.map((sw) => (
                    <HaSwitchCard
                      key={sw.entity_id}
                      sw={sw}
                      isAdmin={isAdmin}
                      busy={busy}
                      cardPending={Boolean(pendingIds[sw.entity_id])}
                      cardNotice={cardNotices[sw.entity_id]}
                      stepUpValid={stepUpValid}
                      authFailed={authFailed}
                      compactMode={compactMode}
                      onOpenDetails={setSelectedDeviceEntityId}
                      onAllowlistSwitch={onAllowlistSwitch}
                      onControlSwitch={onControlSwitch}
                      runEntityAction={runEntityAction}
                    />
                  ))}
                  {roomLights.map((lt) => (
                    <HaLightCard
                      key={lt.entity_id}
                      lt={lt}
                      isAdmin={isAdmin}
                      busy={busy}
                      cardPending={Boolean(pendingIds[lt.entity_id])}
                      cardNotice={cardNotices[lt.entity_id]}
                      stepUpValid={stepUpValid}
                      authFailed={authFailed}
                      compactMode={compactMode}
                      onOpenDetails={setSelectedDeviceEntityId}
                      onAllowlistEntity={allowEntityFn}
                      onControlLight={onControlLight}
                      runEntityAction={runEntityAction}
                    />
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      ) : null}

      {/* Flat Device Sections (fallback when rooms metadata is absent) */}
      {deviceRooms.length === 0 ? (
        <>
          {showSwitches ? (
            <div className="hg-exp-detail-box" style={{ marginBottom: "1rem" }}>
              <strong>Physical Smart Switches · Home Assistant ({switches.length})</strong>
              <div className="hg-small">
                Real local Home Assistant hardware switches (distinct from Software Simulator).
              </div>
              {switches.length === 0 ? (
                <p className="hg-small" style={{ marginTop: "0.5rem" }}>
                  No physical <code>switch.*</code> entities synchronized from Home Assistant yet.
                </p>
              ) : (
                <div className="hg-ha-device-grid">
                  {switches.map((sw) => (
                    <HaSwitchCard
                      key={sw.entity_id}
                      sw={sw}
                      isAdmin={isAdmin}
                      busy={busy}
                      cardPending={Boolean(pendingIds[sw.entity_id])}
                      cardNotice={cardNotices[sw.entity_id]}
                      stepUpValid={stepUpValid}
                      authFailed={authFailed}
                      onAllowlistSwitch={onAllowlistSwitch}
                      onControlSwitch={onControlSwitch}
                      runEntityAction={runEntityAction}
                    />
                  ))}
                </div>
              )}
            </div>
          ) : null}

          {showClimates && climates.length > 0 ? (
            <div className="hg-exp-detail-box" style={{ marginBottom: "1rem" }}>
              <strong>Room Climate &amp; AC · Home Assistant ({climates.length})</strong>
              <div className="hg-ha-device-grid">
                {climates.map((cl) => (
                  <HaClimateCard
                    key={cl.entity_id}
                    cl={cl}
                    isAdmin={isAdmin}
                    busy={busy}
                    cardPending={Boolean(pendingIds[cl.entity_id])}
                    cardNotice={cardNotices[cl.entity_id]}
                    stepUpValid={stepUpValid}
                    authFailed={authFailed}
                    onAllowlistEntity={allowEntityFn}
                    onControlClimate={onControlClimate}
                    runEntityAction={runEntityAction}
                  />
                ))}
              </div>
            </div>
          ) : null}

          {showLights && lights.length > 0 ? (
            <div className="hg-exp-detail-box" style={{ marginBottom: "1rem" }}>
              <strong>Lights · Home Assistant ({lights.length})</strong>
              <div className="hg-ha-device-grid">
                {lights.map((lt) => (
                  <HaLightCard
                    key={lt.entity_id}
                    lt={lt}
                    isAdmin={isAdmin}
                    busy={busy}
                    cardPending={Boolean(pendingIds[lt.entity_id])}
                    cardNotice={cardNotices[lt.entity_id]}
                    stepUpValid={stepUpValid}
                    authFailed={authFailed}
                    onAllowlistEntity={allowEntityFn}
                    onControlLight={onControlLight}
                    runEntityAction={runEntityAction}
                  />
                ))}
              </div>
            </div>
          ) : null}
        </>
      ) : null}

      {!compactMode && showSwitches && deviceRooms.length > 0 && visibleDeviceSwitches.length > 0 ? (
        <div className="hg-exp-detail-box" style={{ marginBottom: "1rem" }}>
          <strong>Physical Smart Switches · Home Assistant ({switches.length})</strong>
          <div className="hg-small">
            Real local Home Assistant hardware switches (distinct from Software Simulator).
          </div>
        </div>
      ) : null}

      {showSensors && visibleSensors.length > 0 ? (
        <div className="hg-exp-detail-box" style={{ marginBottom: "1rem" }}>
          <strong>Environment, Energy &amp; Diagnostic Sensors ({visibleSensors.length})</strong>
          {compactMode ? (
            <div className="hg-sensor-grid">
              {visibleSensors.map((sr) => (
                <button
                  key={sr.entity_id}
                  type="button"
                  className={`hg-sensor-tile ${sr.online ? "" : "hg-sensor-tile-offline"}`}
                  onClick={() => setSelectedDeviceEntityId(sr.entity_id)}
                >
                  <span className="hg-small" style={{ opacity: 0.78 }}>
                    {sr.room}
                  </span>
                  <strong style={{ fontSize: "0.9rem" }}>{sr.friendly_name}</strong>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.4rem", marginTop: "0.15rem" }}>
                    <span className={`hg-badge ${sr.online ? "hg-badge-ok" : "hg-badge-warn"}`}>
                      {sr.online
                        ? `${sr.value}${sr.unit_of_measurement ? ` ${sr.unit_of_measurement}` : ""}`
                        : "Unavailable"}
                    </span>
                  </div>
                </button>
              ))}
            </div>
          ) : (
            <ul className="hg-clean-list" style={{ marginTop: "0.45rem", maxHeight: "220px", overflowY: "auto" }}>
              {visibleSensors.map((sr) => (
                <li
                  key={sr.entity_id}
                  className="hg-small"
                  style={{ display: "flex", justifyContent: "space-between", gap: "0.5rem", marginBottom: "0.25rem" }}
                >
                  <span>
                    <strong>{sr.room}</strong> · {sr.friendly_name} (<code>{sr.entity_id}</code>)
                  </span>
                  <span className={`hg-badge ${sr.online ? "hg-badge-ok" : "hg-badge-warn"}`}>
                    {sr.value}
                    {sr.unit_of_measurement ? ` ${sr.unit_of_measurement}` : ""}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      ) : null}

      {surfaceMode === "smart_home" || surfaceMode === "devices" ? (
        <details className="hg-sh-tech-drawer">
          <summary>
            <span>
              <strong>Technical Diagnostics &amp; Home Assistant Bridge</strong> (
              {status} · {haIntegration?.ws_active ? "WebSocket Live" : "WebSocket Idle"} ·{" "}
              {entities.length} entities)
            </span>
          </summary>
          <div style={{ marginTop: "0.85rem" }}>
            {bridgeSummaryBlock}
            <div className="hg-grid-2">
              <div className="hg-exp-detail-box">
                <strong>Relevant Sensor States ({relevantSensors.length})</strong>
                {relevantSensors.length === 0 ? (
                  <p className="hg-small" style={{ marginTop: "0.35rem" }}>
                    No door, motion, occupancy, lock, or availability entities synchronized yet.
                  </p>
                ) : (
                  <ul className="hg-clean-list" style={{ marginTop: "0.45rem" }}>
                    {relevantSensors.map((sensor) => (
                      <li
                        key={sensor.entity_id}
                        className="hg-small"
                        style={{ display: "flex", justifyContent: "space-between", gap: "0.5rem", marginBottom: "0.3rem" }}
                      >
                        <span>
                          <strong>{sensor.friendly_name}</strong> · <code>{sensor.entity_id}</code> (
                          {sensor.category})
                        </span>
                        <span className={`hg-badge ${sensor.available ? "hg-badge-ok" : "hg-badge-warn"}`}>
                          {sensor.state}
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              <div className="hg-exp-detail-box">
                <strong>Discovered Entities ({entities.length})</strong>
                {entities.length === 0 ? (
                  <p className="hg-small" style={{ marginTop: "0.35rem" }}>
                    Connect and synchronize with Home Assistant to list live entities.
                  </p>
                ) : (
                  <ul className="hg-clean-list" style={{ marginTop: "0.45rem", maxHeight: "220px", overflowY: "auto" }}>
                    {entities.slice(0, 30).map((ent) => (
                      <li
                        key={ent.entity_id}
                        className="hg-small"
                        style={{ display: "flex", justifyContent: "space-between", gap: "0.5rem", marginBottom: "0.25rem" }}
                      >
                        <span>
                          <code>{ent.entity_id}</code> · {ent.friendly_name}
                        </span>
                        <span className="hg-badge">{ent.state}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
            {events.length > 0 ? (
              <div style={{ marginTop: "0.85rem" }}>
                <strong className="hg-small">Recent Home Assistant WebSocket Events</strong>
                <ul className="hg-clean-list" style={{ marginTop: "0.4rem" }}>
                  {events.slice(0, 8).map((ev) => (
                    <li key={ev.dedup_key} className="hg-small" style={{ marginBottom: "0.25rem" }}>
                      <strong>{ev.event_type}</strong> · <code>{ev.entity_id}</code> →{" "}
                      <strong>{ev.current_state}</strong> · {formatLocalTime(ev.occurred_at_utc)}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
          </div>
        </details>
      ) : surfaceMode === "operations" || surfaceMode === "integrations" ? (
        <>
          {surfaceMode === "integrations" ? bridgeSummaryBlock : null}
          <div className="hg-grid-2">
            <div className="hg-exp-detail-box">
              <strong>Relevant Sensor States ({relevantSensors.length})</strong>
              {relevantSensors.length === 0 ? (
                <p className="hg-small" style={{ marginTop: "0.35rem" }}>
                  No door, motion, occupancy, lock, or availability entities synchronized yet.
                </p>
              ) : (
                <ul className="hg-clean-list" style={{ marginTop: "0.45rem" }}>
                  {relevantSensors.map((sensor) => (
                    <li
                      key={sensor.entity_id}
                      className="hg-small"
                      style={{ display: "flex", justifyContent: "space-between", gap: "0.5rem", marginBottom: "0.3rem" }}
                    >
                      <span>
                        <strong>{sensor.friendly_name}</strong> · <code>{sensor.entity_id}</code> (
                        {sensor.category})
                      </span>
                      <span className={`hg-badge ${sensor.available ? "hg-badge-ok" : "hg-badge-warn"}`}>
                        {sensor.state}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="hg-exp-detail-box">
              <strong>Discovered Entities ({entities.length})</strong>
              {entities.length === 0 ? (
                <p className="hg-small" style={{ marginTop: "0.35rem" }}>
                  Connect and synchronize with Home Assistant to list live entities.
                </p>
              ) : (
                <ul className="hg-clean-list" style={{ marginTop: "0.45rem", maxHeight: "220px", overflowY: "auto" }}>
                  {entities.slice(0, 30).map((ent) => (
                    <li
                      key={ent.entity_id}
                      className="hg-small"
                      style={{ display: "flex", justifyContent: "space-between", gap: "0.5rem", marginBottom: "0.25rem" }}
                    >
                      <span>
                        <code>{ent.entity_id}</code> · {ent.friendly_name}
                      </span>
                      <span className="hg-badge">{ent.state}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>

          {events.length > 0 ? (
            <div style={{ marginTop: "1rem" }}>
              <strong className="hg-small">Recent Home Assistant WebSocket Events</strong>
              <ul className="hg-clean-list" style={{ marginTop: "0.4rem" }}>
                {events.slice(0, 8).map((ev) => (
                  <li key={ev.dedup_key} className="hg-small" style={{ marginBottom: "0.25rem" }}>
                    <strong>{ev.event_type}</strong> · <code>{ev.entity_id}</code> →{" "}
                    <strong>{ev.current_state}</strong> · {formatLocalTime(ev.occurred_at_utc)}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </>
      ) : null}

      {selectedDeviceEntityId &&
      (detailClimate || detailLight || detailSwitch || detailLock || detailSensor) ? (
        <div
          className="hg-modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label="Device details"
          onClick={(e) => {
            if (e.target === e.currentTarget) {
              setSelectedDeviceEntityId(null);
            }
          }}
        >
          <div className="hg-modal-card">
            <div className="hg-modal-header">
              <div>
                <p className="hg-eyebrow">
                  {detailClimate?.room ??
                    detailLight?.room ??
                    detailSwitch?.room ??
                    detailLock?.room ??
                    detailSensor?.room ??
                    "Device"}
                </p>
                <h3 className="hg-card-title" style={{ margin: 0 }}>
                  {detailClimate?.friendly_name ??
                    detailLight?.friendly_name ??
                    detailSwitch?.friendly_name ??
                    detailLock?.friendly_name ??
                    detailSensor?.friendly_name}
                </h3>
              </div>
              <button
                type="button"
                className="hg-btn hg-btn-sm hg-btn-ghost"
                onClick={() => setSelectedDeviceEntityId(null)}
              >
                Close
              </button>
            </div>

            {detailClimate ? (
              <HaClimateCard
                cl={detailClimate}
                isAdmin={isAdmin}
                busy={busy}
                cardPending={Boolean(pendingIds[detailClimate.entity_id])}
                cardNotice={cardNotices[detailClimate.entity_id]}
                stepUpValid={stepUpValid}
                authFailed={authFailed}
                compactMode={false}
                onAllowlistEntity={allowEntityFn}
                onControlClimate={onControlClimate}
                runEntityAction={runEntityAction}
              />
            ) : null}

            {detailLight ? (
              <HaLightCard
                lt={detailLight}
                isAdmin={isAdmin}
                busy={busy}
                cardPending={Boolean(pendingIds[detailLight.entity_id])}
                cardNotice={cardNotices[detailLight.entity_id]}
                stepUpValid={stepUpValid}
                authFailed={authFailed}
                compactMode={false}
                onAllowlistEntity={allowEntityFn}
                onControlLight={onControlLight}
                runEntityAction={runEntityAction}
              />
            ) : null}

            {detailSwitch ? (
              <HaSwitchCard
                sw={detailSwitch}
                isAdmin={isAdmin}
                busy={busy}
                cardPending={Boolean(pendingIds[detailSwitch.entity_id])}
                cardNotice={cardNotices[detailSwitch.entity_id]}
                stepUpValid={stepUpValid}
                authFailed={authFailed}
                compactMode={false}
                onAllowlistSwitch={onAllowlistSwitch}
                onControlSwitch={onControlSwitch}
                runEntityAction={runEntityAction}
              />
            ) : null}

            {detailLock ? (
              <HaLockCard
                lk={detailLock}
                isAdmin={isAdmin}
                busy={busy}
                cardPending={Boolean(pendingIds[detailLock.entity_id])}
                cardNotice={cardNotices[detailLock.entity_id]}
                stepUpValid={stepUpValid}
                authFailed={authFailed}
                compactMode={false}
                onAllowlistEntity={allowEntityFn}
                onControlLock={onControlLock}
                runEntityAction={runEntityAction}
              />
            ) : null}

            {detailSensor ? (
              <div className="hg-exp-detail-box">
                <dl className="hg-kv">
                  <dt>Reading</dt>
                  <dd>
                    <strong>
                      {detailSensor.online
                        ? `${detailSensor.value}${detailSensor.unit_of_measurement ? ` ${detailSensor.unit_of_measurement}` : ""}`
                        : "Unavailable"}
                    </strong>
                  </dd>
                  <dt>Category</dt>
                  <dd>{detailSensor.sensor_kind}</dd>
                  <dt>Availability</dt>
                  <dd>{detailSensor.online ? "Online" : "Unavailable"}</dd>
                  <dt>Last Updated</dt>
                  <dd>
                    {detailSensor.last_updated_utc
                      ? formatLocalTime(detailSensor.last_updated_utc)
                      : "Unknown"}
                  </dd>
                </dl>
              </div>
            ) : null}

            {automationExecutions.some((ex) => ex.target_entity_id === selectedDeviceEntityId) ? (
              <div className="hg-exp-detail-box" style={{ marginTop: "0.75rem" }}>
                <strong className="hg-small">Recent Verification History</strong>
                <ul className="hg-clean-list" style={{ marginTop: "0.35rem" }}>
                  {automationExecutions
                    .filter((ex) => ex.target_entity_id === selectedDeviceEntityId)
                    .slice(0, 5)
                    .map((ex) => (
                      <li key={ex.id} className="hg-small" style={{ marginBottom: "0.25rem" }}>
                        <span className={`hg-badge ${ex.verified ? "hg-badge-ok" : "hg-badge-warn"}`}>
                          {ex.verification_stage}
                        </span>{" "}
                        {ex.detail} · {formatLocalTime(ex.executed_at_utc)}
                      </li>
                    ))}
                </ul>
              </div>
            ) : null}

            <details className="hg-details" style={{ marginTop: "0.75rem" }}>
              <summary>Technical details</summary>
              <dl className="hg-kv">
                <dt>Home Assistant Entity ID</dt>
                <dd>
                  <code>{selectedDeviceEntityId}</code>
                </dd>
              </dl>
            </details>
          </div>
        </div>
      ) : null}
    </section>
  );
}
