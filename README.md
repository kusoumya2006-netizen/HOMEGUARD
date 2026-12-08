# HOMEGUARD AI

> **Status:** Phase 0 — Environment & Repository Setup ONLY.  
> **Disclaimer:** HOMEGUARD AI is **NOT production-ready** and **NOT safety-certified**. No application logic, APIs, FSM, speech pipeline, or database schemas are implemented in Phase 0.

## Constraints (v1 Baseline)
- 100% local and offline operation (zero cloud AI APIs, zero external databases, zero cloud notifications).
- Parent dashboard restricted strictly to the household LAN.
- Manufacturer-independent smart-door adapter boundary (`DoorAdapterPort` + `SimulatorAdapter`).

## Phase 0 Repository Structure
- `backend/homeguard/` — Backend Python package skeleton (`config`, `domain`, `persistence`, `adapters`, `orchestrator`, `tasks`, `safety`, `security`, `api`).
- `frontend/` — Minimal Vite + React + TypeScript baseline (zero external CDNs/fonts).
- `speech_worker/` — Isolated voice worker package placeholder.
- `config/` — Sample non-secret configuration templates.
- `ops/` — Local egress-isolation baseline checks and firewall reference templates.
- `scripts/` — Environment verification scripts (`check_sqlcipher.py`, `verify_offline_cache.py`).
- `tests/` — Test hierarchy (`unit/`, `integration/`, `privacy/`, `fixtures/audio/`, `chaos/`).

## Setup & Tooling

### Backend (Python >= 3.12)
Preferred with `uv`:
```bash
uv sync --locked
uv run ruff check .
uv run mypy backend tests scripts
uv run pytest
```

Standard `venv` fallback (if `uv` is unavailable):
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --no-build-isolation -e ".[dev]"
ruff check .
mypy backend tests scripts
pytest
```

### Frontend (Node + npm)
```bash
cd frontend
npm ci --offline   # or `npm install` on first online cache population
npm run build
```

## Offline & Verification Checks

Run all available Phase 0 checks without outbound network access (once dependencies are cached locally in `.venv` and `frontend/node_modules`):
```bash
uv sync --offline --locked
uv run --offline ruff check .
uv run --offline mypy backend tests scripts
uv run --offline pytest
npm --prefix frontend run build
uv run --offline python scripts/check_sqlcipher.py
uv run --offline python scripts/verify_offline_cache.py
./ops/verify_egress_isolation.sh
```

Note: `ops/verify_egress_isolation.sh` verifies whether non-RFC1918 outbound network access is blocked in the current shell/sandbox environment and documents host firewall configuration (`pf` on macOS, `nftables` on Linux) for deployment.
