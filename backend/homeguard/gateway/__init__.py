"""Controlled Integration Gateway boundary enforcing egress allowlisting & offline policy."""

from homeguard.gateway.policy import EgressBlockedError, IntegrationGateway

__all__ = ["EgressBlockedError", "IntegrationGateway"]
