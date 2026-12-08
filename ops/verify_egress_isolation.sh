#!/usr/bin/env bash
# Phase 0 Local Egress-Isolation Baseline Check
# Verifies whether non-RFC1918 outbound network access is blocked in the current
# runtime/sandbox environment. Does NOT modify host firewall configuration.

set -euo pipefail

echo "=== HOMEGUARD AI — Outbound Egress Isolation Check ==="
echo "Target: 1.1.1.1:443 (non-RFC1918 public address; no payload sent)"

python3 - <<'PY'
import socket
import sys

sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
sock.settimeout(2.0)
try:
    sock.connect(("1.1.1.1", 443))
except OSError as exc:
    print(f"EGRESS_BLOCKED (PASS): Outbound non-RFC1918 connection prevented ({exc})")
    sys.exit(0)
finally:
    sock.close()

print(
    "EGRESS_ALLOWED (WARN): Outbound non-RFC1918 TCP connection succeeded.\n"
    "Host firewall / network namespace egress rules must be applied before\n"
    "running production core/AI services (see ops/README.md)."
)
sys.exit(2)
PY
