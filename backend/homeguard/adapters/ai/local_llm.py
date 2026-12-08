"""Loopback-only optional local LLM provider with automatic deterministic fallback."""

from __future__ import annotations

import ipaddress
import json
from collections.abc import Sequence
from urllib.parse import urlparse

import httpx

from homeguard.adapters.ai.deterministic import DeterministicIntentClassifier
from homeguard.adapters.ai.models import (
    IntentClassification,
    IntentType,
    LLMHealthReport,
    LLMProviderError,
)


def validate_loopback_endpoint(base_url: str) -> str:
    """Reject any non-loopback or non-HTTP URL so cloud/LAN LLM calls are impossible."""
    parsed = urlparse(base_url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise LLMProviderError(f"Invalid local LLM endpoint URL: {base_url!r}")
    host = parsed.hostname.lower()
    if host != "localhost":
        try:
            ip = ipaddress.ip_address(host)
        except ValueError as exc:
            raise LLMProviderError(
                f"Remote host {host!r} rejected: local LLM must stay on loopback"
            ) from exc
        if not ip.is_loopback:
            raise LLMProviderError(
                f"Non-loopback IP {host!r} rejected: local LLM must stay on 127.0.0.1/::1"
            )
    return base_url.rstrip("/")


class LocalLoopbackLLMProvider:
    """Optional loopback HTTP client (e.g. llama-server) with <=2.5s timeout & fallback."""

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:8080",
        enabled: bool = False,
        timeout_sec: float = 2.5,
        fallback: DeterministicIntentClassifier | None = None,
    ) -> None:
        self._base_url = validate_loopback_endpoint(base_url)
        if not (0.1 <= timeout_sec <= 2.5):
            raise ValueError("timeout_sec must be in [0.1, 2.5]")
        self._enabled = enabled
        self._timeout_sec = float(timeout_sec)
        self._fallback = fallback or DeterministicIntentClassifier()
        self._last_degraded = not enabled

    def classify_intent(self, step_title: str | None, text: str) -> IntentClassification:
        if not self._enabled:
            self._last_degraded = True
            return self._fallback.classify_intent(step_title, text)
        try:
            with httpx.Client(timeout=self._timeout_sec) as client:
                resp = client.post(
                    f"{self._base_url}/v1/chat/completions",
                    json={
                        "temperature": 0.0,
                        "messages": [
                            {"role": "system", "content": "Classify intent JSON strictly."},
                            {"role": "user", "content": f"Step: {step_title or 'none'}\n{text}"},
                        ],
                    },
                )
            resp.raise_for_status()
            data = resp.json()
            raw = data["choices"][0]["message"]["content"]
            parsed = json.loads(raw)
            intent = IntentType(str(parsed["intent"]))
            confidence = max(0.0, min(1.0, float(parsed.get("confidence", 0.5))))
            self._last_degraded = False
            return IntentClassification(
                intent=intent,
                confidence=confidence,
                claimed_step_completed=(intent == IntentType.COMPLETE_STEP and confidence >= 0.75),
                safety_flag=bool(parsed.get("safety_flag", False)),
                reason=str(parsed.get("reason", "local_llm")),
                source="local_llm",
            )
        except Exception:
            self._last_degraded = True
            return self._fallback.classify_intent(step_title, text)

    def answer_faq(self, faq_entries: Sequence[tuple[str, str]], query: str) -> str | None:
        return self._fallback.answer_faq(faq_entries, query)

    def health_check(self) -> LLMHealthReport:
        if not self._enabled:
            return LLMHealthReport(
                available=False,
                endpoint_host=self._base_url,
                degraded=True,
                detail="llm_disabled_deterministic_active",
            )
        try:
            with httpx.Client(timeout=self._timeout_sec) as client:
                resp = client.get(f"{self._base_url}/health")
            ok = resp.status_code == 200
            return LLMHealthReport(
                available=ok,
                endpoint_host=self._base_url,
                degraded=not ok,
                detail="ok" if ok else f"http_{resp.status_code}",
            )
        except Exception:
            return LLMHealthReport(
                available=False,
                endpoint_host=self._base_url,
                degraded=True,
                detail="unreachable_deterministic_fallback",
            )
