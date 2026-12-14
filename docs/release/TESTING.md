# Testing and Verification

## Test layout

| Location | Focus |
|---|---|
| `tests/unit/` | Configuration, adapters, logging, key metadata and development utilities |
| `tests/integration/` | Application lifecycle, persistence, door simulator, routine, help/emergency and parent API |
| `tests/privacy/` | Audio privacy and zeroization behavior |
| `tests/chaos/` | Recovery, scheduler and reliability/failure-oriented scenarios |
| `native/macos_speech/Tests/` | Native macOS Speech adapter conversion, zeroization, timeout, cancellation and mocked recognition tests (`swift test`) |
| `frontend/tests/` | Dashboard behavior and frontend regression tests |

## Commands

From the repository root:

```bash
uv run --offline ruff check .
uv run --offline mypy backend tests scripts speech_worker
uv run --offline pytest -v
uv run --offline python scripts/run_dev_scenarios.py --json
npm --prefix frontend test
npm --prefix frontend run build
```

For the optional macOS Speech Swift package (macOS host):

```bash
cd native/macos_speech && swift test
```

Additional environment checks:

```bash
uv run python scripts/check_sqlcipher.py
uv run python scripts/verify_offline_cache.py
./ops/verify_egress_isolation.sh
```

The egress script checks the current host/sandbox network behavior and provides firewall reference guidance. Its result is environment-specific.

## What the suites cover

The checked-in test modules indicate coverage for:

- application health and lifecycle persistence;
- SQLCipher schema, backup/restore, key rotation and recovery;
- door/button adapter behavior and simulator API;
- arrival, routine, help and emergency workflows;
- Experience Centre sandbox isolation, Virtual Hardware Lab (`aiphone_*` isolation + `switchbot_*` `DoorAdapterPort`/timeout recovery), AI Guide grounding/safety rules, and Data & Privacy safeguards;
- authentication, RBAC and parent API;
- privacy cleanup and audio-buffer zeroization;
- scheduler/recovery reliability;
- deterministic 9-scenario local runner (`scripts/run_dev_scenarios.py`);
- frontend dashboard, Experience Centre, Guide drawer and Data & Privacy behavior.

## Reporting results

Do not copy historical test counts into a release claim without rerunning the current checkout. Record the exact command, environment, date, pass/fail totals and any skipped tests. Browser-only flows (including TOTP QR enrollment and household member removal) require manual end-to-end verification in addition to unit or API tests.

## Known verification gaps

- Real door hardware and vendor API behavior are not tested by simulator tests.
- Physical microphone/speaker behavior is not established by simulated speech-provider tests.
- A successful TypeScript build does not prove browser interaction correctness.
- Production key-provider, TLS and appliance deployment need platform-specific validation.
