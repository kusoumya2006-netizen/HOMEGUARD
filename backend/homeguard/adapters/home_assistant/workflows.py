"""Purpose-driven Home Assistant workflow automation & state verification engine."""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime, tzinfo
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from homeguard.adapters.home_assistant.home_assistant_client import HomeAssistantClientError
from homeguard.adapters.home_assistant.service import (
    HomeAssistantIntegrationService,
    HomeAssistantIntegrationSnapshot,
)
from homeguard.domain.enums import Role
from homeguard.smarthome.models import HaAutomationExecutionRecord, HaAutomationRuleRecord
from homeguard.smarthome.repository import SmartDeviceRepository

if TYPE_CHECKING:
    from homeguard.persistence.session_repository import SessionRepository

_WEEKDAY_TOKENS: tuple[str, ...] = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _hhmm_to_minutes(raw: Any) -> int | None:
    if not isinstance(raw, str) or ":" not in raw:
        return None
    parts = raw.strip().split(":", 1)
    try:
        hh = int(parts[0])
        mm = int(parts[1])
    except ValueError:
        return None
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        return None
    return hh * 60 + mm


def _is_schedule_active(conditions: dict[str, Any], now_local: datetime) -> tuple[bool, str | None]:
    days = conditions.get("days_of_week")
    if isinstance(days, list) and days:
        allowed_days = {str(d).strip().upper()[:3] for d in days}
        today_tok = _WEEKDAY_TOKENS[now_local.weekday()]
        if today_tok not in allowed_days:
            return False, f"Schedule excludes {today_tok}."

    start_m = _hhmm_to_minutes(conditions.get("start_hhmm"))
    end_m = _hhmm_to_minutes(conditions.get("end_hhmm"))
    if start_m is not None and end_m is not None:
        cur_m = now_local.hour * 60 + now_local.minute
        if start_m <= end_m:
            in_window = start_m <= cur_m <= end_m
        else:
            # Overnight schedule (e.g., 21:00 to 07:00)
            in_window = cur_m >= start_m or cur_m <= end_m
        if not in_window:
            return (
                False,
                f"Outside configured time window "
                f"({conditions.get('start_hhmm')}–{conditions.get('end_hhmm')}).",
            )
    return True, None


class HomeAssistantWorkflowEngine:
    """Executes parent-configured HA rules with cooldowns, schedule bounds, & verification."""

    def __init__(
        self,
        *,
        ha_integration: HomeAssistantIntegrationService,
        smart_repo: SmartDeviceRepository,
        session_repo: SessionRepository | None = None,
        timezone_name_fn: Callable[[], str] = lambda: "UTC",
        utc_now_fn: Callable[[], datetime] = lambda: datetime.now(tz=UTC),
    ) -> None:
        self._ha = ha_integration
        self._smart_repo = smart_repo
        self._session_repo = session_repo
        self._timezone_name_fn = timezone_name_fn
        self._utc_now_fn = utc_now_fn

    def _local_now(self) -> datetime:
        utc_now = self._utc_now_fn().astimezone(UTC)
        tz_name = self._timezone_name_fn() or "UTC"
        tz: tzinfo = UTC
        with contextlib.suppress(Exception):
            tz = ZoneInfo(tz_name)
        return utc_now.astimezone(tz)

    def _find_climate_temp(
        self,
        entity_id: str,
        snap: HomeAssistantIntegrationSnapshot,
    ) -> float | None:
        for cl in snap.climates:
            if cl.entity_id == entity_id and cl.online and cl.current_temperature is not None:
                return cl.current_temperature
        return None

    def _is_already_satisfied(
        self,
        rule: HaAutomationRuleRecord,
        snap: HomeAssistantIntegrationSnapshot,
    ) -> tuple[bool, str | None]:
        """Avoid redundant service calls / oscillation when HA state already matches target."""
        eid = rule.target_entity_id
        dom = rule.action_domain
        act = rule.action_name
        params = rule.action_params

        if dom == "climate":
            cl = next((c for c in snap.climates if c.entity_id == eid), None)
            if cl is None:
                return False, None
            if act == "turn_off" and cl.state.lower() == "off":
                return True, f"Climate '{cl.friendly_name}' is already off."
            if act == "set_hvac_mode":
                req_mode = str(params.get("hvac_mode") or "").lower()
                if req_mode and cl.state.lower() == req_mode:
                    return True, f"Climate '{cl.friendly_name}' already in mode '{req_mode}'."
            if act == "set_temperature":
                req_temp = params.get("temperature")
                req_mode = str(params.get("hvac_mode") or "").lower()
                if isinstance(req_temp, int | float) and cl.target_temperature is not None:
                    mode_ok = not req_mode or cl.state.lower() == req_mode
                    if mode_ok and abs(cl.target_temperature - float(req_temp)) < 0.3:
                        return True, f"Target temperature already {req_temp}°C."
        elif dom == "switch":
            sw = next((s for s in snap.switches if s.entity_id == eid), None)
            if sw is not None:
                if act == "turn_on" and sw.state.lower() == "on":
                    return True, f"Switch '{sw.friendly_name}' is already on."
                if act == "turn_off" and sw.state.lower() == "off":
                    return True, f"Switch '{sw.friendly_name}' is already off."
        elif dom == "light":
            lt = next((x for x in snap.lights if x.entity_id == eid), None)
            if lt is not None:
                if act == "turn_on" and lt.state.lower() == "on":
                    req_b = params.get("brightness_pct")
                    if req_b is None or lt.brightness_pct == int(req_b):
                        return True, f"Light '{lt.friendly_name}' is already on."
                if act == "turn_off" and lt.state.lower() == "off":
                    return True, f"Light '{lt.friendly_name}' is already off."
        elif dom == "lock":
            lk = next((x for x in snap.locks if x.entity_id == eid), None)
            if lk is not None and act == "lock" and lk.state.lower() == "locked":
                return True, f"Lock '{lk.friendly_name}' is already locked."
        return False, None

    def _check_entity_available(
        self,
        rule: HaAutomationRuleRecord,
        snap: HomeAssistantIntegrationSnapshot,
    ) -> tuple[bool, str | None]:
        if not snap.connected:
            return False, "Home Assistant integration is disconnected."
        ent = next(
            (e for e in snap.discovered_entities if e.entity_id == rule.target_entity_id),
            None,
        )
        if ent is None:
            return False, f"Target entity '{rule.target_entity_id}' not discovered."
        if not ent.available:
            return False, f"Target entity '{rule.target_entity_id}' is currently unavailable."
        return True, None

    def _check_threshold_conditions(
        self,
        rule: HaAutomationRuleRecord,
        snap: HomeAssistantIntegrationSnapshot,
    ) -> tuple[bool, str | None]:
        cond = rule.conditions
        min_temp = cond.get("min_temp_c")
        max_temp = cond.get("max_temp_c")
        if min_temp is None and max_temp is None:
            return True, None
        cur_temp = self._find_climate_temp(rule.target_entity_id, snap)
        if cur_temp is None:
            return False, f"Current temperature unavailable for '{rule.target_entity_id}'."
        if isinstance(min_temp, int | float) and cur_temp < float(min_temp):
            return False, f"Temperature {cur_temp:.1f}°C below threshold {float(min_temp):.1f}°C."
        if isinstance(max_temp, int | float) and cur_temp > float(max_temp):
            return False, f"Temperature {cur_temp:.1f}°C above threshold {float(max_temp):.1f}°C."
        return True, None

    async def execute_rule(
        self,
        rule: HaAutomationRuleRecord,
        *,
        trigger_source: str,
        actor_id: str,
        actor_role: Role,
        force_manual: bool = False,
    ) -> HaAutomationExecutionRecord:
        """Execute one HA automation rule with schedule/cooldown/idempotency/verification."""
        snap = self._ha.get_snapshot()
        now_utc = self._utc_now_fn().astimezone(UTC)

        if actor_role != Role.ADMIN_PARENT:
            raise HomeAssistantClientError(
                "Only an Admin Parent can run Home Assistant workflow rules.",
                error_code="HA_PARENT_REQUIRED",
            )
        if rule.action_domain == "lock" and rule.action_name.lower() in {"unlock", "open"}:
            raise HomeAssistantClientError(
                "Automation workflows are strictly forbidden from unlocking doors.",
                error_code="HA_LOCK_UNLOCK_FORBIDDEN",
            )

        if not force_manual:
            if not rule.enabled:
                return self._record_skip(
                    rule=rule,
                    trigger_source=trigger_source,
                    actor_id=actor_id,
                    detail="Rule is disabled.",
                    rule_outcome="SKIPPED_POLICY",
                )
            sched_ok, sched_msg = _is_schedule_active(rule.conditions, self._local_now())
            if not sched_ok:
                return self._record_skip(
                    rule=rule,
                    trigger_source=trigger_source,
                    actor_id=actor_id,
                    detail=sched_msg or "Outside schedule.",
                    rule_outcome="SKIPPED_SCHEDULE",
                )
            last_exec = _parse_iso(rule.last_executed_at_utc)
            if last_exec is not None:
                elapsed = (now_utc - last_exec).total_seconds()
                if elapsed < float(rule.cooldown_seconds):
                    rem = int(rule.cooldown_seconds - elapsed)
                    return self._record_skip(
                        rule=rule,
                        trigger_source=trigger_source,
                        actor_id=actor_id,
                        detail=f"Cooldown active ({rem}s remaining) to prevent command loops.",
                        rule_outcome="SKIPPED_COOLDOWN",
                    )
            thresh_ok, thresh_msg = self._check_threshold_conditions(rule, snap)
            if not thresh_ok:
                return self._record_skip(
                    rule=rule,
                    trigger_source=trigger_source,
                    actor_id=actor_id,
                    detail=thresh_msg or "Temperature condition not met.",
                    rule_outcome="SKIPPED_POLICY",
                )

        avail_ok, avail_msg = self._check_entity_available(rule, snap)
        if not avail_ok:
            rec = self._smart_repo.record_ha_automation_execution(
                rule_id=rule.id,
                trigger_source=trigger_source,
                target_entity_id=rule.target_entity_id,
                action_domain=rule.action_domain,
                action_name=rule.action_name,
                params=rule.action_params,
                verification_stage="VERIFICATION_UNAVAILABLE",
                verified=False,
                detail=avail_msg or "Target unavailable.",
                actor_id=actor_id,
                rule_outcome="SKIPPED_UNAVAILABLE",
                update_last_executed=False,
            )
            self._ha.refresh_workflow_caches()
            return rec

        already_ok, already_msg = self._is_already_satisfied(rule, snap)
        if already_ok and not force_manual:
            return self._record_skip(
                rule=rule,
                trigger_source=trigger_source,
                actor_id=actor_id,
                detail=already_msg or "Already at desired state.",
                rule_outcome="STATE_VERIFIED",
            )

        if not self._ha.is_entity_allowlisted(rule.target_entity_id):
            rec = self._smart_repo.record_ha_automation_execution(
                rule_id=rule.id,
                trigger_source=trigger_source,
                target_entity_id=rule.target_entity_id,
                action_domain=rule.action_domain,
                action_name=rule.action_name,
                params=rule.action_params,
                verification_stage="SKIPPED",
                verified=False,
                detail=(
                    f"Entity '{rule.target_entity_id}' is not allowlisted for HOMEGUARD control."
                ),
                actor_id=actor_id,
                rule_outcome="SKIPPED_POLICY",
                update_last_executed=False,
            )
            self._ha.refresh_workflow_caches()
            return rec

        stage = "EXECUTION_FAILED"
        verified = False
        detail = ""
        try:
            stage, verified, detail = await self._dispatch_and_verify(
                rule=rule,
                actor_id=actor_id,
                actor_role=actor_role,
            )
        except HomeAssistantClientError as exc:
            stage = "EXECUTION_FAILED"
            verified = False
            detail = f"{exc.error_code}: {exc}"

        rec = self._smart_repo.record_ha_automation_execution(
            rule_id=rule.id,
            trigger_source=trigger_source,
            target_entity_id=rule.target_entity_id,
            action_domain=rule.action_domain,
            action_name=rule.action_name,
            params=rule.action_params,
            verification_stage=stage,
            verified=verified,
            detail=detail,
            actor_id=actor_id,
            rule_outcome=(
                stage
                if stage
                in {
                    "STATE_VERIFIED",
                    "VERIFICATION_FAILED",
                    "EXECUTION_COMPLETED",
                    "EXECUTION_FAILED",
                }
                else "EXECUTION_FAILED"
            ),
            update_last_executed=True,
        )
        self._ha.refresh_workflow_caches()
        return rec

    def _record_skip(
        self,
        *,
        rule: HaAutomationRuleRecord,
        trigger_source: str,
        actor_id: str,
        detail: str,
        rule_outcome: str,
    ) -> HaAutomationExecutionRecord:
        rec = self._smart_repo.record_ha_automation_execution(
            rule_id=rule.id,
            trigger_source=trigger_source,
            target_entity_id=rule.target_entity_id,
            action_domain=rule.action_domain,
            action_name=rule.action_name,
            params=rule.action_params,
            verification_stage="SKIPPED",
            verified=False,
            detail=detail,
            actor_id=actor_id,
            rule_outcome=rule_outcome,
            update_last_executed=False,
        )
        self._ha.refresh_workflow_caches()
        return rec

    async def _dispatch_and_verify(
        self,
        *,
        rule: HaAutomationRuleRecord,
        actor_id: str,
        actor_role: Role,
    ) -> tuple[str, bool, str]:
        eid = rule.target_entity_id
        dom = rule.action_domain
        act = rule.action_name
        p = rule.action_params

        if dom == "climate":
            if act == "set_temperature":
                cur_cl = next(
                    (c for c in self._ha.get_snapshot().climates if c.entity_id == eid),
                    None,
                )
                req_hvac = str(p.get("hvac_mode") or "").strip().lower()
                if cur_cl is not None and cur_cl.state.lower() == "off":
                    if req_hvac and req_hvac != "off":
                        await self._ha.execute_climate_action(
                            entity_id=eid,
                            action="set_hvac_mode",
                            hvac_mode=req_hvac,
                            actor_id=actor_id,
                            actor_role=actor_role,
                        )
                    else:
                        await self._ha.execute_climate_action(
                            entity_id=eid,
                            action="turn_on",
                            actor_id=actor_id,
                            actor_role=actor_role,
                        )
            updated_cl = await self._ha.execute_climate_action(
                entity_id=eid,
                action=act,  # type: ignore[arg-type]
                actor_id=actor_id,
                actor_role=actor_role,
                hvac_mode=str(p["hvac_mode"]) if p.get("hvac_mode") else None,
                temperature=float(p["temperature"]) if p.get("temperature") is not None else None,
                fan_mode=str(p["fan_mode"]) if p.get("fan_mode") else None,
                swing_mode=str(p["swing_mode"]) if p.get("swing_mode") else None,
                preset_mode=str(p["preset_mode"]) if p.get("preset_mode") else None,
            )
            verified = True
            checks: list[str] = [f"state={updated_cl.state}"]
            if (act == "turn_off" and updated_cl.state.lower() != "off") or (
                act == "turn_on" and updated_cl.state.lower() == "off"
            ):
                verified = False
            elif act == "set_hvac_mode" and p.get("hvac_mode"):
                verified = updated_cl.state.lower() == str(p["hvac_mode"]).strip().lower()
            elif act == "set_temperature" and p.get("temperature") is not None:
                req_t = float(p["temperature"])
                verified = (
                    updated_cl.state.lower() != "off"
                    and updated_cl.target_temperature is not None
                    and abs(updated_cl.target_temperature - req_t) <= 0.5
                )
                checks.append(f"target={updated_cl.target_temperature}°C")
            stage = "STATE_VERIFIED" if verified else "VERIFICATION_FAILED"
            status_word = "verified" if verified else "verification failed"
            return (
                stage,
                verified,
                f"{updated_cl.friendly_name} {status_word} ({', '.join(checks)}).",
            )

        if dom == "light":
            updated_lt = await self._ha.execute_light_action(
                entity_id=eid,
                action=act,  # type: ignore[arg-type]
                actor_id=actor_id,
                actor_role=actor_role,
                brightness_pct=int(p["brightness_pct"])
                if p.get("brightness_pct") is not None
                else None,
                color_temp_kelvin=int(p["color_temp_kelvin"])
                if p.get("color_temp_kelvin") is not None
                else None,
            )
            expected = "on" if act == "turn_on" else ("off" if act == "turn_off" else None)
            verified = expected is None or updated_lt.state.lower() == expected
            stage = "STATE_VERIFIED" if verified else "VERIFICATION_FAILED"
            return stage, verified, f"{updated_lt.friendly_name} reported '{updated_lt.state}'."

        if dom == "switch":
            updated_sw = await self._ha.execute_switch_action(
                entity_id=eid,
                action=act,  # type: ignore[arg-type]
                actor_id=actor_id,
                actor_role=actor_role,
            )
            expected = "on" if act == "turn_on" else ("off" if act == "turn_off" else None)
            verified = expected is None or updated_sw.state.lower() == expected
            stage = "STATE_VERIFIED" if verified else "VERIFICATION_FAILED"
            return stage, verified, f"{updated_sw.friendly_name} reported '{updated_sw.state}'."

        if dom == "lock":
            if act != "lock":
                raise HomeAssistantClientError(
                    "Automations may only execute lock.lock, never unlock.",
                    error_code="HA_LOCK_UNLOCK_FORBIDDEN",
                )
            updated_lk, lock_stage = await self._ha.execute_lock_action(
                entity_id=eid,
                action="lock",
                actor_id=actor_id,
                actor_role=actor_role,
                confirm_sensitive=True,
                initiated_by_ai=False,
            )
            verified = lock_stage == "STATE_VERIFIED"
            return (
                lock_stage,
                verified,
                f"{updated_lk.friendly_name} reported '{updated_lk.state}'.",
            )

        raise HomeAssistantClientError(
            f"Unsupported automation action domain '{dom}'.",
            error_code="HA_UNSUPPORTED_DOMAIN",
        )

    async def trigger_workflow(
        self,
        *,
        trigger_type: str,
        actor_id: str,
        actor_role: Role,
    ) -> dict[str, Any]:
        """Run all enabled rules matching ``trigger_type`` plus contextual household summary."""
        clean_trig = trigger_type.strip().upper()
        rules = [
            r
            for r in self._smart_repo.list_ha_automation_rules()
            if r.trigger_type == clean_trig
        ]
        executions: list[dict[str, Any]] = []
        for rule in rules:
            if not rule.enabled:
                continue
            rec = await self.execute_rule(
                rule,
                trigger_source=clean_trig,
                actor_id=actor_id,
                actor_role=actor_role,
                force_manual=False,
            )
            executions.append(asdict(rec))

        snap = self._ha.get_snapshot()
        summary = self.build_workflow_summary(snap)
        return {
            "trigger_type": clean_trig,
            "executions": executions,
            "summary": summary,
        }

    def build_workflow_summary(
        self,
        snap: HomeAssistantIntegrationSnapshot | None = None,
    ) -> dict[str, Any]:
        """Build real-hardware departure, bedtime, and environmental readiness summary."""
        s = snap or self._ha.get_snapshot()
        active_lights = [
            lt.friendly_name for lt in s.lights if lt.online and lt.state.lower() == "on"
        ]
        active_climates = [
            f"{cl.room} ({cl.state})"
            for cl in s.climates
            if cl.online and cl.state.lower() != "off"
        ]
        unlocked_locks = [
            lk.friendly_name for lk in s.locks if lk.online and lk.state.lower() != "locked"
        ]
        open_doors = [
            lk.friendly_name for lk in s.locks if lk.door_state == "open"
        ]
        unavailable_devices = [
            ent.friendly_name
            for ent in s.discovered_entities
            if ent.domain in {"lock", "climate", "light", "switch", "camera"} and not ent.available
        ]
        pending_tasks: list[str] = []
        if self._session_repo is not None:
            with contextlib.suppress(Exception):
                active_sess = self._session_repo.get_latest_session()
                if active_sess is not None and active_sess.ended_at_utc is None:
                    steps = self._session_repo.get_routine_steps(active_sess.routine_id)
                    done_ids = {
                        st.step_id
                        for st in self._session_repo.get_session_step_states(active_sess.id)
                    }
                    pending_tasks = [st.title for st in steps if st.id not in done_ids]

        weather_note: str | None = None
        if (
            s.weather is not None
            and s.weather.state.lower()
            in {"rainy", "pouring", "lightning-rainy", "snowy"}
        ):
            weather_note = (
                f"Outdoor weather is '{s.weather.state}'"
                + (
                    f" ({s.weather.temperature}°C)"
                    if s.weather.temperature is not None
                    else ""
                )
                + " — pack umbrella or warm layers before leaving."
            )

        return {
            "all_locks_secured": len(unlocked_locks) == 0 and len(s.locks) > 0,
            "unlocked_locks": unlocked_locks,
            "open_doors": open_doors,
            "active_lights": active_lights,
            "active_climates": active_climates,
            "unavailable_devices": unavailable_devices,
            "pending_routine_tasks": pending_tasks,
            "weather_advisory": weather_note,
            "active_safety_alerts": sum(
                1
                for a in s.safety_alerts
                if a.status == "ACTIVE" and a.severity in {"CRITICAL", "HIGH"}
            ),
        }
