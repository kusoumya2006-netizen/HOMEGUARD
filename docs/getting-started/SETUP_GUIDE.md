# Setup Guide

## Prerequisites

- Python 3.12+
- `uv`
- Node.js and npm
- A platform/environment supported by the locked SQLCipher dependency

The project uses a Python `pyproject.toml`/ `uv.lock` and a separate npm lockfile in `frontend/`.

## Clone and install

```bash
git clone https://github.com/kusoumya2006-netizen/HOMEGUARD.git
cd HOMEGUARD
uv sync --locked
```

Install frontend dependencies:

```bash
cd frontend
npm ci
cd ..
```

## Start backend

For a persistent local development data directory:

```bash
mkdir -p local_dev_data
chmod 700 local_dev_data
PYTHONPATH=backend \
HOMEGUARD_APP__ENVIRONMENT=development \
HOMEGUARD_PERSISTENCE__DATA_DIR="$PWD/local_dev_data" \
HOMEGUARD_DEV_DB_KEY_PLACEHOLDER=dev-local-sqlcipher-key-not-for-prod \
uv run uvicorn --factory homeguard.app:create_app --host 127.0.0.1 --port 8443
```

The backend is launched with the `homeguard.app:create_app` ASGI factory and binds to `127.0.0.1:8443`. Keep this terminal running.

## Start frontend

In a second terminal from the repository root:

```bash
cd frontend
npm run dev
```

Open the local URL printed by Vite. The current development setup is expected to use `http://127.0.0.1:5173`.

## Development parent account

The repository includes `scripts/init_parent_account.py` for development account initialization and recovery tasks. Inspect its help before use:

```bash
HOMEGUARD_APP__ENVIRONMENT=development \
HOMEGUARD_PERSISTENCE__DATA_DIR="$PWD/local_dev_data" \
HOMEGUARD_DEV_DB_KEY_PLACEHOLDER=dev-local-sqlcipher-key-not-for-prod \
uv run --offline python scripts/init_parent_account.py --help
```

Use a unique strong password. Do not put credentials in shell history shared with others, screenshots, issue reports or documentation.

## Configuration

- `config/homeguard.example.yaml` is a non-secret example configuration.
- `backend/homeguard/config/settings.py` defines the typed settings and `HOMEGUARD_` environment prefix with nested `__` delimiter.
- Persistence settings should be explicitly configured for a persistent local development database.
- `.env.example` is a placeholder template, not a production secret store.

Do not copy development defaults into an appliance deployment without reviewing host binding, key custody, TLS, firewall and caregiver policy.

## Useful checks

From repository root:

```bash
uv run --offline ruff check .
uv run --offline mypy backend tests scripts speech_worker
uv run --offline pytest -v
uv run --offline python scripts/run_dev_scenarios.py --json
npm --prefix frontend test
npm --prefix frontend run build
uv run --offline python scripts/check_sqlcipher.py
uv run --offline python scripts/verify_offline_cache.py
```

The egress-isolation script is an environment check/reference helper, not a substitute for a reviewed host firewall policy:

```bash
./ops/verify_egress_isolation.sh
```

## Troubleshooting

### Backend starts with temporary storage

Set `HOMEGUARD_PERSISTENCE__DATA_DIR` explicitly and use the same directory for account initialization and application startup.

### SQLCipher is unavailable

Check the platform's wheel/build prerequisites and the locked dependency installation. The application intentionally refuses to silently substitute plaintext SQLite.

### Frontend cannot reach backend

Confirm both processes are running, inspect the Vite proxy configuration and check the backend readiness endpoint. Do not solve this by exposing the backend publicly.

### Login fails after resetting a development account

Ensure the reset script and running backend point to the same `HOMEGUARD_PERSISTENCE__DATA_DIR`.

### TOTP QR does not display

Do not disable MFA or reuse an exposed setup secret as a workaround. Check the pending enrollment response, Settings state and QR rendering in the browser; cancel/restart enrollment and rotate exposed provisioning material as appropriate.
