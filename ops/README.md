# HOMEGUARD AI — Local Egress Isolation Baseline (`ops/`)

Per `architecture.md` §1, core and AI processes must operate with outbound non-RFC1918 network traffic blocked.

## Running the Baseline Egress Probe
```bash
./ops/verify_egress_isolation.sh
```
- Exit code `0` (`EGRESS_BLOCKED`): Current environment/sandbox blocks non-RFC1918 outbound TCP connections.
- Exit code `2` (`EGRESS_ALLOWED`): Host shell currently allows outbound internet traffic; apply host firewall or isolated container/network-namespace rules before running core/AI workloads.

## Host Firewall Reference (Deployment Target — Not Applied Automatically in Phase 0)
- **Linux (`nftables`):** Drop outbound non-RFC1918 traffic (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `127.0.0.0/8`) for the dedicated `homeguard` service UID / internal bridge.
- **macOS (`pf`):** Anchor rule blocking outbound traffic from the `homeguard` service user to non-RFC1918 destinations (`pass out proto tcp to { 127.0.0.0/8, 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16 }`, `block drop out all`).
