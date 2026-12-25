"""Default-deny Integration Gateway & outbound egress allowlist policy."""

from __future__ import annotations

import ipaddress
import logging
from dataclasses import dataclass
from urllib.parse import urlparse

from homeguard.config.logging import log_diagnostic
from homeguard.config.settings import IntegrationGatewaySettings

logger = logging.getLogger("homeguard.gateway")


class EgressBlockedError(PermissionError):
    """Raised when an outbound URL violates the Integration Gateway allowlist or offline mode."""

    def __init__(self, message: str, *, error_code: str = "GATEWAY_EGRESS_BLOCKED") -> None:
        super().__init__(message)
        self.error_code = error_code


@dataclass(slots=True)
class IntegrationGateway:
    """Enforces default-deny outbound networking, offline mode, & local-LAN isolation."""

    settings: IntegrationGatewaySettings

    @property
    def offline_mode(self) -> bool:
        return self.settings.offline_mode

    def set_offline_mode(self, enabled: bool) -> bool:
        self.settings.offline_mode = enabled
        log_diagnostic(
            logger,
            logging.INFO,
            "security_audit",
            fields={"outcome": "ok"},
        )
        return enabled

    @staticmethod
    def _is_private_or_loopback_host(host: str) -> bool:
        lowered = host.lower().strip()
        if lowered in {"localhost", "127.0.0.1", "::1"} or lowered.endswith(".local"):
            return True
        try:
            ip = ipaddress.ip_address(lowered)
        except ValueError:
            return False
        return ip.is_loopback or ip.is_private

    def assert_local_only(self, url: str, *, purpose: str) -> None:
        """Verify URL targets only loopback or private LAN (e.g., Ollama, Home Assistant)."""
        parsed = urlparse(url.strip())
        host = (parsed.hostname or "").lower()
        if parsed.scheme not in {"http", "https", "ws", "wss"} or not host:
            raise EgressBlockedError(f"Invalid local integration URL for {purpose}.")
        if not self._is_private_or_loopback_host(host):
            log_diagnostic(
                logger,
                logging.WARNING,
                "security_audit",
                fields={"outcome": "rejected", "error_code": "LOCAL_ONLY_VIOLATION"},
            )
            raise EgressBlockedError(
                f"Blocked non-local {purpose} host '{host}'. Local intelligence and home devices "
                "must stay within loopback or private LAN.",
                error_code="LOCAL_ONLY_VIOLATION",
            )

    def derive_websocket_url(self, base_url: str, *, path: str = "/api/websocket") -> str:
        """Validate local-only Home Assistant base URL and derive its WebSocket endpoint."""
        cleaned = base_url.strip().rstrip("/")
        self.assert_local_only(cleaned, purpose="home_assistant_ws")
        parsed = urlparse(cleaned)
        ws_scheme = "wss" if parsed.scheme in {"https", "wss"} else "ws"
        norm_path = path if path.startswith("/") else f"/{path}"
        return f"{ws_scheme}://{parsed.netloc}{norm_path}"

    def assert_external_allowed(self, url: str, *, purpose: str) -> None:
        """Fail closed unless offline_mode is False and host matches allowlist over HTTPS."""
        parsed = urlparse(url.strip())
        host = (parsed.hostname or "").lower()
        if self.settings.offline_mode:
            log_diagnostic(
                logger,
                logging.INFO,
                "security_audit",
                fields={"outcome": "blocked", "error_code": "OFFLINE_MODE_ACTIVE"},
            )
            raise EgressBlockedError(
                f"Integration Gateway offline mode is active; '{purpose}' is paused.",
                error_code="OFFLINE_MODE_ACTIVE",
            )
        if not self.settings.allow_outbound_integrations:
            raise EgressBlockedError(
                f"Outbound integrations are disabled; '{purpose}' refused.",
                error_code="OUTBOUND_DISABLED",
            )
        allowed = {h.lower() for h in self.settings.allowed_external_hosts}
        if parsed.scheme != "https" or host not in allowed:
            log_diagnostic(
                logger,
                logging.WARNING,
                "security_audit",
                fields={"outcome": "rejected", "error_code": "GATEWAY_EGRESS_BLOCKED"},
            )
            raise EgressBlockedError(
                f"Integration Gateway blocked unauthorized outbound destination '{host}' "
                f"for {purpose}.",
                error_code="GATEWAY_EGRESS_BLOCKED",
            )
