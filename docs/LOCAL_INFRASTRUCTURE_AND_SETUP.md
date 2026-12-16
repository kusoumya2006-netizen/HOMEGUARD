# HOMEGUARD AI — Local-First Infrastructure, Setup & Operations Guide

**Architecture Version:** Locked Architecture v1.0 (`Local-First, Controlled Connectivity`)

---

## 1. Local Infrastructure Topology

| Component | Target Production Hardware | Current PoC / Status |
|---|---|---|
| Application, Orchestrator & Local AI | **MacBook Air M3** (Apple Silicon + Metal GPU) | Packaged as native **`dist/HOMEGUARD.app`** (`Cocoa + WKWebView`) running React UI + Python FastAPI on `127.0.0.1:8443` backed by `local_dev_data` |
| Local LLM Inference | **Ollama + `qwen3:8b`** (Apple GPU offload) | Implemented (`OllamaClient`, `num_gpu=99` on Apple Silicon) with deterministic local companion fallback when `ollama` is not installed |
| Encrypted Persistence | **SQLCipher AES-256 + WAL** (`local_dev_data`) | Implemented & verified (`LATEST_SCHEMA_VERSION = 7`) |
| Smart-Home Orchestration | **UTM VM — Home Assistant OS** + Matter Server | Implemented (`HomeAssistantAdapter` with retries, automations/scenes, & step-up lock gating) + honest `SIMULATOR_FALLBACK` |
| Door / Lock Hardware | **SwitchBot Hub 3 + Lock Ultra 74** | Vendor boundary preserved (`DoorAdapterPort`); explicit distinction between local Matter/HA control & cloud-only SwitchBot features |
| Backups & Disaster Recovery | **QNAP NAS TS-231P** (SMB vault & backups) | Implemented (`QnapNasStorageService`: atomic `.enc`/`.meta.json` sync, vault indexer, & disconnect-safe operation via `HOMEGUARD_NAS__*`) |
| Household Mobile Access | **iPhone / iPad via Home Assistant App** | Connects over local household Wi-Fi to Home Assistant OS (no standalone native HOMEGUARD iOS app claimed) |
| External Email Sync | **Google Gmail API v1 (Read-Only OAuth 2.0 PKCE)** | Implemented up to `HOMEGUARD_GMAIL__CLIENT_ID` configuration boundary |

---

## 2. Environment Configuration Boundary

Copy `.env.example` or export environment variables before starting the backend:

### Required Local Persistence & Auth
- `HOMEGUARD_APP__ENVIRONMENT=development` (or `local_appliance` when hardening for Mac mini LAN deployment)
- `HOMEGUARD_PERSISTENCE__DATA_DIR=/path/to/0700/data_dir`
- `HOMEGUARD_DEV_DB_KEY_PLACEHOLDER=<32+-char-key>` (development only; production uses local key provider)

### Optional Parent-Authorized Gmail Read-Only Sync
- `HOMEGUARD_GMAIL__CLIENT_ID=<Google Cloud OAuth Desktop/Web Client ID>`
- `HOMEGUARD_GMAIL__CLIENT_SECRET=<Optional for PKCE / required for confidential web client>`
- `HOMEGUARD_GMAIL__REDIRECT_URI=http://127.0.0.1:5173/gmail-callback`
- Enforced OAuth scope: `https://www.googleapis.com/auth/gmail.readonly` (broader write/send/delete scopes are rejected fail-closed).

### Optional Local Home Assistant Integration
- `HOMEGUARD_HOME_ASSISTANT__ENABLED=true`
- `HOMEGUARD_HOME_ASSISTANT__BASE_URL=http://127.0.0.1:8123` (must be loopback or private LAN)
- `HOMEGUARD_HOME_ASSISTANT__TOKEN=<Long-Lived Access Token>`

### Optional Local Ollama + Qwen3 (Apple Silicon GPU)
- `HOMEGUARD_LOCAL_AI__PROVIDER=ollama`
- `HOMEGUARD_LOCAL_AI__OLLAMA_BASE_URL=http://127.0.0.1:11434` (public cloud LLM endpoints are rejected at config validation)
- `HOMEGUARD_LOCAL_AI__MODEL_NAME=qwen3:8b`
- `HOMEGUARD_LOCAL_AI__USE_APPLE_GPU=true`
- Setup command on MacBook Air M3: `ollama pull qwen3:8b && ollama serve`

### Optional QNAP NAS TS-231P Vault & Backups
- Mount SMB share via dedicated least-privilege NAS account (e.g. `homeguard_backup`) at `/Volumes/HomeguardVault`.
- `HOMEGUARD_NAS__ENABLED=true`
- `HOMEGUARD_NAS__MOUNT_PATH=/Volumes/HomeguardVault`
- `HOMEGUARD_NAS__HOST=192.168.1.50` (validated private LAN / loopback / `.local` only)
- `HOMEGUARD_NAS__SHARE_NAME=HomeguardVault`

### Native macOS Application (`HOMEGUARD.app`)
Build and launch the standalone native Cocoa + WKWebView app (bundles `frontend/dist` and auto-manages the local Python hub):
```bash
bash scripts/build_macos_app.sh
open dist/HOMEGUARD.app
```

### Vercel Frontend Connection (`https://homeguard-roan.vercel.app`)
HOMEGUARD's backend stays local on your home host (SQLCipher DB, Ollama Qwen3, Home Assistant, QNAP NAS). Do not expose `127.0.0.1:8443` directly to the public internet without TLS + authenticated private ingress (for example **Tailscale Serve/Private Access** or **Cloudflare Tunnel + Zero Trust Access**):
- **Vercel (`frontend` root directory)**: set `VITE_HOMEGUARD_API_BASE_URL=https://<your-secured-homeguard-backend-origin>`
- **Local FastAPI backend**: set `HOMEGUARD_SECURITY__CORS_ALLOWED_ORIGINS='["https://homeguard-roan.vercel.app"]'` (backend automatically issues `SameSite=None; Secure` session cookies across the HTTPS origin).

### Integration Gateway & Host Network Hardening
- `HOMEGUARD_GATEWAY__OFFLINE_MODE=false` (set `true` or toggle in **Settings** for strict zero-egress offline operation)
- `HOMEGUARD_GATEWAY__ALLOWED_EXTERNAL_HOSTS=["accounts.google.com","oauth2.googleapis.com","gmail.googleapis.com"]`
- For Mac mini appliance deployment, restrict macOS Application Firewall / `pf` rules to private LAN ingress on the dashboard port and deny arbitrary outbound internet traffic except allowlisted OAuth/Gmail endpoints when enabled.

---

## 3. Secure Startup & Shutdown

### Backend Startup (loopback PoC)
```bash
HOMEGUARD_APP__ENVIRONMENT=development \
HOMEGUARD_PERSISTENCE__DATA_DIR=/Users/kumarsubramanian/Downloads/HOMEGUARD/local_dev_data \
HOMEGUARD_DEV_DB_KEY_PLACEHOLDER=dev-local-sqlcipher-key-not-for-prod \
uv run --offline python -m homeguard.app
```

### Frontend Startup
```bash
cd frontend
npm run dev
```

### Clean Shutdown
- Send `SIGTERM` (`Ctrl-C`) to the FastAPI (`uvicorn`) process so lifespan cleanup stops adapters, detaches controllers, cancels `homeguard-storage-monitor`, and flushes SQLCipher connections cleanly before exit.
- Never delete `.wal`/`.shm` files or reset `local_dev_data/homeguard.db`.

---

## 4. Offline Guarantees

When internet access is disabled (physically or via **Settings → Enable Strict Offline Mode**):
- Family profiles, private parent isolation, household chores, resources/grocery alerts, routines, arrival FSM, local voice fallback, encrypted backups, and emergency fast paths continue operating at 100%.
- Previously synchronized Gmail weekly proposals, schedules, conflicts, and source references remain readable, editable, and approvable from SQLCipher.
- Live Gmail synchronization fails gracefully (`OFFLINE_MODE_ACTIVE`) without affecting core safety or routine availability.
- Local Companion falls back seamlessly to deterministic household Q&A when Ollama is offline or not installed.
