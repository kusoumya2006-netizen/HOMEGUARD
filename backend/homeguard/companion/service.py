"""Local Ollama + Qwen client & permission-aware HOMEGUARD Companion service."""

from __future__ import annotations

import logging
import platform
import re
import sys
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from typing import Any, Literal, Protocol

import httpx

from homeguard.adapters.home_assistant.client import HomeAssistantAdapter, HomeAssistantSnapshot
from homeguard.companion.proactive import (
    HorizonSelector,
    HouseholdBriefing,
    analyze_household_state,
)
from homeguard.config.logging import log_diagnostic
from homeguard.config.settings import LocalAiSettings
from homeguard.domain.enums import Role
from homeguard.gateway.policy import EgressBlockedError, IntegrationGateway
from homeguard.gmail.repository import GmailRepository, ProposedWeeklyTaskRecord
from homeguard.persistence.household_repository import HouseholdRepository

logger = logging.getLogger("homeguard.companion")

_GROCERY_ADD_RE = re.compile(
    r"(?:add|put)\s+([a-z0-9\s\-]{2,40}?)\s+(?:to|on)\s+(?:the\s+)?(?:grocery|shopping)\s+list",
    re.IGNORECASE,
)
_CHORE_ADD_RE = re.compile(
    r"(?:remind|assign|add)\s+(?:chore\s+)?(.{3,60}?)\s+(?:for|to)\s+([a-z0-9\s\-]{2,30})",
    re.IGNORECASE,
)


class OllamaTransport(Protocol):
    """Protocol abstracting local Ollama HTTP calls for deterministic unit testing."""

    def get_json(self, url: str, *, timeout_sec: float) -> tuple[int, dict[str, Any]]: ...

    def post_json(
        self,
        url: str,
        *,
        json_body: dict[str, Any],
        timeout_sec: float,
    ) -> tuple[int, dict[str, Any]]: ...


class HttpxOllamaTransport:
    """Real loopback/private-LAN HTTP transport for local Ollama."""

    def get_json(self, url: str, *, timeout_sec: float) -> tuple[int, dict[str, Any]]:
        with httpx.Client(timeout=timeout_sec, follow_redirects=False) as client:
            res = client.get(url)
        try:
            body = res.json()
        except ValueError:
            body = {}
        return res.status_code, body if isinstance(body, dict) else {}

    def post_json(
        self,
        url: str,
        *,
        json_body: dict[str, Any],
        timeout_sec: float,
    ) -> tuple[int, dict[str, Any]]:
        with httpx.Client(timeout=timeout_sec, follow_redirects=False) as client:
            res = client.post(url, json=json_body)
        try:
            body = res.json()
        except ValueError:
            body = {}
        return res.status_code, body if isinstance(body, dict) else {}


@dataclass(frozen=True, slots=True)
class OllamaHealth:
    available: bool
    provider: str
    model_name: str
    model_installed: bool
    detail: str
    apple_silicon_gpu: bool = False
    acceleration_detail: str = "CPU / non-Apple host"


@dataclass(frozen=True, slots=True)
class CompanionChatResponse:
    reply: str
    engine_used: Literal["ollama_local", "deterministic_fallback"]
    model_name: str
    offline_fallback_used: bool
    cloud_ai_used: bool
    memory_hits: int
    proposed_action: dict[str, Any] | None
    executed_action: dict[str, Any] | None
    safety_note: str
    briefing_horizon: str = "morning"
    recommendations: tuple[dict[str, Any], ...] = ()


class OllamaClient:
    """Local Ollama client strictly gated to loopback/LAN URLs."""

    def __init__(
        self,
        *,
        settings: LocalAiSettings,
        gateway: IntegrationGateway,
        transport: OllamaTransport | None = None,
    ) -> None:
        self._settings = settings
        self._gateway = gateway
        self._transport: OllamaTransport = transport or HttpxOllamaTransport()

    def _apple_gpu_info(self) -> tuple[bool, str]:
        is_apple_silicon = sys.platform == "darwin" and platform.machine() == "arm64"
        if is_apple_silicon and self._settings.use_apple_gpu:
            return True, "Apple Silicon Metal GPU offload enabled"
        if is_apple_silicon:
            return False, "Apple Silicon CPU mode (Metal offload disabled)"
        return False, "CPU / non-Apple host"

    def check_health(self) -> OllamaHealth:
        apple_gpu, accel_detail = self._apple_gpu_info()
        if self._settings.provider == "deterministic_fallback":
            return OllamaHealth(
                available=False,
                provider="deterministic_fallback",
                model_name=self._settings.model_name,
                model_installed=False,
                detail="Deterministic local fallback explicitly selected.",
                apple_silicon_gpu=apple_gpu,
                acceleration_detail=accel_detail,
            )
        base = self._settings.ollama_base_url.rstrip("/")
        try:
            self._gateway.assert_local_only(base, purpose="ollama_health")
            code, body = self._transport.get_json(f"{base}/api/tags", timeout_sec=2.0)
        except (httpx.HTTPError, EgressBlockedError, OSError):
            return OllamaHealth(
                available=False,
                provider="ollama",
                model_name=self._settings.model_name,
                model_installed=False,
                detail=(
                    "Local Ollama service is not running on this machine; deterministic "
                    "offline companion fallback stays active."
                ),
                apple_silicon_gpu=apple_gpu,
                acceleration_detail=accel_detail,
            )
        if code != 200:
            return OllamaHealth(
                available=False,
                provider="ollama",
                model_name=self._settings.model_name,
                model_installed=False,
                detail=f"Ollama returned HTTP {code}; fallback active.",
                apple_silicon_gpu=apple_gpu,
                acceleration_detail=accel_detail,
            )
        models = body.get("models")
        installed_names: list[str] = []
        if isinstance(models, list):
            for entry in models:
                if isinstance(entry, dict) and entry.get("name"):
                    installed_names.append(str(entry["name"]))
        target_family = self._settings.model_name.split(":", 1)[0]
        model_installed = any(
            name == self._settings.model_name
            or name.startswith(f"{self._settings.model_name}:")
            or name == target_family
            or name.startswith(f"{target_family}:")
            for name in installed_names
        )
        return OllamaHealth(
            available=model_installed,
            provider="ollama",
            model_name=self._settings.model_name,
            model_installed=model_installed,
            detail=(
                f"Ollama ready with {self._settings.model_name} ({accel_detail})."
                if model_installed
                else f"Ollama running, but '{self._settings.model_name}' is not installed locally."
            ),
            apple_silicon_gpu=apple_gpu,
            acceleration_detail=accel_detail,
        )

    def generate_chat_reply(self, *, system_prompt: str, user_prompt: str) -> str | None:
        if self._settings.provider == "deterministic_fallback":
            return None
        base = self._settings.ollama_base_url.rstrip("/")
        apple_gpu, _ = self._apple_gpu_info()
        payload: dict[str, Any] = {
            "model": self._settings.model_name,
            "stream": False,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if apple_gpu:
            payload["options"] = {"num_gpu": 99}
        try:
            self._gateway.assert_local_only(base, purpose="ollama_chat")
            code, body = self._transport.post_json(
                f"{base}/api/chat",
                json_body=payload,
                timeout_sec=self._settings.request_timeout_sec,
            )
        except (httpx.HTTPError, EgressBlockedError, OSError):
            log_diagnostic(
                logger,
                logging.INFO,
                "health_check",
                fields={"outcome": "degraded", "error_code": "OLLAMA_UNAVAILABLE"},
            )
            return None
        if code != 200:
            return None
        msg = body.get("message")
        if isinstance(msg, dict) and isinstance(msg.get("content"), str):
            text = msg["content"].strip()
            return text or None
        return None


class CompanionService:
    """Permission-aware proactive household coordinator grounded in local deterministic facts."""

    def __init__(
        self,
        *,
        household_repo: HouseholdRepository,
        ollama_client: OllamaClient,
        gmail_repo: GmailRepository | None = None,
        ha_adapter: HomeAssistantAdapter | None = None,
    ) -> None:
        self._repo = household_repo
        self._ollama = ollama_client
        self._gmail_repo = gmail_repo
        self._ha_adapter = ha_adapter

    def health(self) -> OllamaHealth:
        return self._ollama.check_health()

    def _gather_authorized_briefing(
        self,
        *,
        account_id: str,
        caller_role: Role,
        member_audience: Literal["parent", "child"],
        horizon_selector: HorizonSelector = "auto",
        today_local: date | None = None,
        now_local: datetime | None = None,
    ) -> tuple[Role, HouseholdBriefing]:
        effective_role = Role.CAREGIVER if member_audience == "child" else caller_role
        chores = self._repo.list_chores()
        resources = self._repo.list_resources()
        dates = self._repo.list_important_dates(caller_role=effective_role)
        maintenance = self._repo.list_maintenance_reminders()
        memories = self._repo.list_memories(caller_role=effective_role)

        gmail_tasks: list[ProposedWeeklyTaskRecord] = []
        if effective_role == Role.ADMIN_PARENT and self._gmail_repo is not None:
            gmail_tasks = self._gmail_repo.list_tasks(account_id)

        ha_snap: HomeAssistantSnapshot | None = None
        if self._ha_adapter is not None:
            ha_snap = self._ha_adapter.get_snapshot()

        briefing = analyze_household_state(
            chores=chores,
            resources=resources,
            important_dates=dates,
            maintenance=maintenance,
            memories=memories,
            gmail_tasks=gmail_tasks,
            ha_snapshot=ha_snap,
            horizon_selector=horizon_selector,
            today_local=today_local,
            now_local=now_local,
        )
        return effective_role, briefing

    def get_briefing(
        self,
        *,
        account_id: str,
        caller_role: Role,
        member_audience: Literal["parent", "child"] = "parent",
        horizon: HorizonSelector = "auto",
        today_local: date | None = None,
        now_local: datetime | None = None,
    ) -> dict[str, Any]:
        """Generate role-scoped daily or weekly briefing separating facts & suggestions."""
        _, briefing = self._gather_authorized_briefing(
            account_id=account_id,
            caller_role=caller_role,
            member_audience=member_audience,
            horizon_selector=horizon,
            today_local=today_local,
            now_local=now_local,
        )
        health = self._ollama.check_health()
        summary = briefing.summary
        engine_used: Literal["ollama_local", "deterministic_fallback"] = "deterministic_fallback"
        if health.available:
            facts_txt = "; ".join(briefing.confirmed_facts) or "none"
            recs_txt = "; ".join(
                f"[{r.urgency.upper()}] {r.title} (Why: {r.why})"
                for r in briefing.recommendations[:5]
            )
            prompt = (
                f"Generate a concise {briefing.horizon} household briefing from ONLY these facts.\n"
                "Do not invent dates or events. Explicitly distinguish facts from suggestions.\n"
                f"Confirmed facts: {facts_txt}\n"
                f"Proactive recommendations: {recs_txt or 'none'}"
            )
            llm_summary = self._ollama.generate_chat_reply(
                system_prompt="You are HOMEGUARD, a calm factual local household coordinator.",
                user_prompt=prompt,
            )
            if llm_summary:
                summary = llm_summary
                engine_used = "ollama_local"

        return {
            "horizon": briefing.horizon,
            "headline": briefing.headline,
            "summary": summary,
            "confirmed_facts": list(briefing.confirmed_facts),
            "recommendations": [asdict(r) for r in briefing.recommendations],
            "schedule_conflicts": list(briefing.schedule_conflicts),
            "engine_used": engine_used,
            "model_name": health.model_name,
            "generated_at_utc": briefing.generated_at_utc,
        }

    def apply_recommendation(
        self,
        *,
        caller_role: Role,
        action_kind: str,
        action_payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Execute an explicitly user-confirmed recommendation with Admin Parent authority."""
        if caller_role != Role.ADMIN_PARENT:
            raise PermissionError(
                "Only an Admin Parent can confirm and apply household schedule or resource changes."
            )

        if action_kind == "APPLY_PLAN":
            steps_applied: list[dict[str, Any]] = []
            raw_items = action_payload.get("items")
            if isinstance(raw_items, list):
                for item in raw_items[:6]:
                    if isinstance(item, dict) and isinstance(item.get("action_kind"), str):
                        sub_payload = item.get("action_payload")
                        steps_applied.append(
                            self.apply_recommendation(
                                caller_role=caller_role,
                                action_kind=str(item["action_kind"]),
                                action_payload=(
                                    dict(sub_payload) if isinstance(sub_payload, dict) else {}
                                ),
                            )
                        )
            return {"applied": True, "kind": "APPLY_PLAN", "results": steps_applied}

        if action_kind == "CREATE_CHORE":
            title = str(action_payload.get("title") or "").strip()
            if len(title) < 2:
                raise ValueError("Chore title must be at least 2 characters.")
            assignee = str(action_payload.get("assigned_member_name") or "Household").strip()
            rec_pat = str(action_payload.get("recurrence") or "ONCE")
            recurrence: Literal["ONCE", "DAILY", "WEEKDAYS", "WEEKLY"] = (
                rec_pat if rec_pat in {"ONCE", "DAILY", "WEEKDAYS", "WEEKLY"} else "ONCE"  # type: ignore[assignment]
            )
            due_raw = action_payload.get("due_date_local")
            due_date = (
                str(due_raw).strip() if isinstance(due_raw, str) and due_raw.strip() else None
            )
            created = self._repo.create_chore(
                title=title,
                assigned_member_name=assignee,
                recurrence=recurrence,
                due_date_local=due_date,
            )
            return {
                "applied": True,
                "kind": "CREATE_CHORE",
                "chore_id": created.id,
                "title": created.title,
            }

        if action_kind == "ADD_GROCERY":
            name = str(action_payload.get("name") or "").strip()
            if not name:
                raise ValueError("Grocery item name is required.")
            cat_raw = str(action_payload.get("category") or "GROCERY")
            category: Literal["GROCERY", "PANTRY", "ESSENTIAL"] = (
                cat_raw if cat_raw in {"GROCERY", "PANTRY", "ESSENTIAL"} else "GROCERY"  # type: ignore[assignment]
            )
            qty = max(0, int(action_payload.get("quantity") or 0))
            res = self._repo.upsert_resource(
                name=name,
                category=category,
                quantity=qty,
                low_stock_threshold=1,
                in_shopping_list=True,
            )
            return {"applied": True, "kind": "ADD_GROCERY", "resource_id": res.id, "name": res.name}

        if action_kind == "CREATE_MAINTENANCE":
            title = str(action_payload.get("title") or "").strip()
            area = str(action_payload.get("area") or "Home").strip()
            interval_days = max(1, min(3650, int(action_payload.get("interval_days") or 30)))
            next_due = str(
                action_payload.get("next_due_local") or date.today().isoformat()
            ).strip()
            maint = self._repo.create_maintenance_reminder(
                title=title,
                area=area,
                interval_days=interval_days,
                next_due_local=next_due,
            )
            return {
                "applied": True,
                "kind": "CREATE_MAINTENANCE",
                "maintenance_id": maint.id,
                "title": maint.title,
            }

        raise ValueError(f"Unsupported recommendation action_kind '{action_kind}'.")

    def chat(
        self,
        *,
        account_id: str,
        caller_role: Role,
        message: str,
        member_audience: Literal["parent", "child"] = "parent",
    ) -> CompanionChatResponse:
        # Strict privacy: child audience view NEVER receives parent-private notes/memories.
        effective_role = Role.CAREGIVER if member_audience == "child" else caller_role
        memories = self._repo.list_memories(caller_role=effective_role)
        chores = self._repo.list_chores()
        resources = self._repo.list_resources()
        dates = self._repo.list_important_dates(caller_role=effective_role)

        low_stock = [r for r in resources if r.low_stock]
        pending_chores = [c for c in chores if c.status == "PENDING"]
        lowered = message.strip().lower()
        today_str = date.today().isoformat()
        tomorrow_str = (date.today() + timedelta(days=1)).isoformat()

        _, briefing = self._gather_authorized_briefing(
            account_id=account_id,
            caller_role=caller_role,
            member_audience=member_audience,
            horizon_selector="auto",
        )

        query_tokens = set(re.findall(r"[a-z0-9]{3,}", lowered))
        relevant_memories = [
            m
            for m in memories
            if query_tokens
            & set(re.findall(r"[a-z0-9]{3,}", f"{m.title.lower()} {m.content.lower()}"))
        ]

        # Deterministic natural-language action parsing & authorization gate
        proposed_action: dict[str, Any] | None = None
        executed_action: dict[str, Any] | None = None
        proactive_reply_hint: str | None = None

        grocery_match = _GROCERY_ADD_RE.search(message)
        chore_match = _CHORE_ADD_RE.search(message)
        if grocery_match:
            item_name = grocery_match.group(1).strip()
            if caller_role == Role.ADMIN_PARENT and member_audience != "child":
                created = self._repo.upsert_resource(
                    name=item_name,
                    category="GROCERY",
                    quantity=0,
                    low_stock_threshold=1,
                    in_shopping_list=True,
                )
                executed_action = {
                    "type": "RESOURCE_ADDED",
                    "item_id": created.id,
                    "name": created.name,
                }
            else:
                proposed_action = {
                    "type": "RESOURCE_ADD_REQUIRES_PARENT",
                    "name": item_name,
                    "reason": "Child or caregiver requests require Admin Parent authorization.",
                }
        elif chore_match:
            chore_title = chore_match.group(1).strip()
            assignee = chore_match.group(2).strip()
            if caller_role == Role.ADMIN_PARENT and member_audience != "child":
                created_chore = self._repo.create_chore(
                    title=chore_title,
                    assigned_member_name=assignee,
                    recurrence="ONCE",
                )
                executed_action = {
                    "type": "CHORE_CREATED",
                    "chore_id": created_chore.id,
                    "title": created_chore.title,
                    "assigned_to": created_chore.assigned_member_name,
                }
            else:
                proposed_action = {
                    "type": "CHORE_CREATE_REQUIRES_PARENT",
                    "title": chore_title,
                    "assigned_to": assignee,
                }
        elif any(
            k in lowered for k in ("assignment", "homework", "exam", "project")
        ) and any(k in lowered for k in ("tomorrow", "due", "tonight", "soon")):
            target_due = tomorrow_str if "tomorrow" in lowered else today_str
            proposed_action = {
                "type": "SCHEDULE_ASSIGNMENT_PREP",
                "requires_confirmation": True,
                "label": "Schedule tonight's focus block & reminder",
                "action_kind": "CREATE_CHORE",
                "action_payload": {
                    "title": "Finish assignment prep tonight",
                    "assigned_member_name": "Child" if member_audience == "child" else "Household",
                    "recurrence": "ONCE",
                    "due_date_local": target_due,
                },
            }
            proactive_reply_hint = (
                f"Your deadline is approaching ({target_due}). Would you like me to schedule "
                "dedicated focus time tonight and create a preparation reminder?"
            )
        elif any(
            k in lowered
            for k in ("running out of groceries", "out of groceries", "need groceries")
        ):
            low_names = ", ".join(r.name for r in low_stock[:5]) or "no low-stock items flagged yet"
            proposed_action = {
                "type": "GROCERY_PROMPT",
                "requires_confirmation": True,
                "known_low_stock": [r.name for r in low_stock[:5]],
            }
            proactive_reply_hint = (
                f"I can add the missing items to your household shopping list (currently low: "
                f"{low_names}). What do you need?"
            )
        elif any(k in lowered for k in ("guest", "visitors", "visiting", "company coming")):
            proposed_action = {
                "type": "CONFIRM_PREPARATION_PLAN",
                "requires_confirmation": True,
                "label": "Create guest preparation checklist & cleaning plan",
                "action_kind": "APPLY_PLAN",
                "action_payload": {
                    "items": [
                        {
                            "action_kind": "CREATE_CHORE",
                            "action_payload": {
                                "title": "Guest weekend living area & entryway clean-up",
                                "assigned_member_name": "Household",
                                "recurrence": "ONCE",
                                "due_date_local": tomorrow_str,
                            },
                        },
                        {
                            "action_kind": "CREATE_CHORE",
                            "action_payload": {
                                "title": "Review groceries & essentials before guests arrive",
                                "assigned_member_name": "Parent",
                                "recurrence": "ONCE",
                                "due_date_local": tomorrow_str,
                            },
                        },
                    ]
                },
            }
            low_note = (
                f" Currently low-stock: {', '.join(r.name for r in low_stock[:4])}."
                if low_stock
                else ""
            )
            proactive_reply_hint = (
                "Would you like me to create a preparation checklist, review groceries and "
                f"schedule household cleaning?{low_note}"
            )
        elif any(
            k in lowered
            for k in ("things to finish", "prioritize", "organize", "conflicts", "briefing")
        ):
            conflicts = briefing.schedule_conflicts
            top_recs = "; ".join(f"{r.title} ({r.why})" for r in briefing.recommendations[:3])
            conflict_note = (
                f" Note: {len(conflicts)} schedule overlap(s) detected in Weekly Plan."
                if conflicts
                else " No schedule overlaps detected in confirmed events."
            )
            proactive_reply_hint = (
                f"Let's organize your priorities. Confirmed status: "
                f"{', '.join(briefing.confirmed_facts)}.{conflict_note} "
                + (f"Suggested focus: {top_recs}." if top_recs else "")
            ).strip()

        chore_preview = ", ".join(
            f"{c.title} ({c.assigned_member_name})" for c in pending_chores[:4]
        )
        proactive_preview = "; ".join(
            f"[{r.urgency}] {r.title} (Why: {r.why})" for r in briefing.recommendations[:4]
        )
        context_lines = [
            f"Current briefing ({briefing.horizon}): {briefing.summary}",
            f"Pending chores ({len(pending_chores)}): " + (chore_preview or "none"),
            f"Low-stock items ({len(low_stock)}): "
            + (", ".join(r.name for r in low_stock[:4]) or "none"),
            f"Upcoming dates ({len(dates)}): "
            + (", ".join(f"{d.title} ({d.date_mm_dd})" for d in dates[:3]) or "none"),
            f"Proactive recommendations: {proactive_preview or 'none'}",
            f"Relevant memories ({len(relevant_memories)}): "
            + (", ".join(f"{m.title}: {m.content}" for m in relevant_memories[:3]) or "none"),
        ]
        sys_prompt = (
            "You are HOMEGUARD, a calm, proactive local household intelligence coordinator. "
            "Do not claim human feelings, never fabricate deadlines or events, distinguish "
            "confirmed facts from suggestions, explain why recommendations matter, and ask before "
            "changing schedules or sensitive settings. "
            + (
                "Keep language warm, simple, and encouraging for a child aged 6-10."
                if member_audience == "child"
                else "Keep answers concise, clear, and action-oriented for household adults."
            )
            + "\nConfirmed Household Context:\n"
            + "\n".join(context_lines)
        )

        llm_reply = self._ollama.generate_chat_reply(
            system_prompt=sys_prompt,
            user_prompt=message.strip(),
        )

        if llm_reply is not None:
            reply_text = llm_reply
            engine_used: Literal["ollama_local", "deterministic_fallback"] = "ollama_local"
            fallback_used = False
        else:
            fallback_used = True
            engine_used = "deterministic_fallback"
            parts: list[str] = []
            if executed_action is not None:
                if executed_action["type"] == "RESOURCE_ADDED":
                    parts.append(
                        f"Added '{executed_action['name']}' to your shared shopping list."
                    )
                elif executed_action["type"] == "CHORE_CREATED":
                    parts.append(
                        f"Added chore '{executed_action['title']}' assigned to "
                        f"{executed_action['assigned_to']}."
                    )
            elif proactive_reply_hint is not None:
                parts.append(proactive_reply_hint)
            elif proposed_action is not None:
                parts.append(
                    "I noted that suggestion, and an Admin Parent can confirm it before updating "
                    "household records."
                )
            elif "morning" in lowered:
                parts.append(briefing.summary)
            elif "evening" in lowered or "check-in" in lowered:
                top_note = (
                    f" Suggested next: {briefing.recommendations[0].title} — "
                    f"{briefing.recommendations[0].why}"
                    if briefing.recommendations
                    else ""
                )
                parts.append(
                    f"Good evening! Today's household check-in shows {len(pending_chores)} "
                    f"open chore(s).{top_note}"
                )
            elif "grocery" in lowered or "pantry" in lowered or "low" in lowered:
                items = ", ".join(r.name for r in low_stock[:5]) or "everything is stocked"
                parts.append(f"Low-stock / shopping list summary: {items}.")
            elif "date" in lowered or "birthday" in lowered or "upcoming" in lowered:
                up = (
                    ", ".join(f"{d.title} ({d.date_mm_dd})" for d in dates[:4])
                    or "no dates saved yet"
                )
                parts.append(f"Important household dates: {up}.")
            elif relevant_memories:
                mem_summary = "; ".join(f"{m.title}: {m.content}" for m in relevant_memories[:2])
                parts.append(f"From approved household memory: {mem_summary}")
            else:
                parts.append(briefing.summary)
            reply_text = " ".join(parts)

        return CompanionChatResponse(
            reply=reply_text,
            engine_used=engine_used,
            model_name=self._ollama.check_health().model_name,
            offline_fallback_used=fallback_used,
            cloud_ai_used=False,
            memory_hits=len(relevant_memories),
            proposed_action=proposed_action,
            executed_action=executed_action,
            safety_note=(
                "Companion recommendations require confirmation and never verify physical tasks or "
                "override deterministic safety rules."
            ),
            briefing_horizon=briefing.horizon,
            recommendations=tuple(asdict(r) for r in briefing.recommendations[:4]),
        )
