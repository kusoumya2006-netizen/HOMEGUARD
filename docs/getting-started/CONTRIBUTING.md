# Contributing

Thank you for considering a contribution to HOMEGUARD AI.

## Before changing code

1. Read the [Architecture](../architecture/ARCHITECTURE.md), [System Design](../architecture/SYSTEM_DESIGN.md) and [Security & Privacy](../security/SECURITY_AND_PRIVACY.md) documents.
2. Confirm whether the behavior is implemented, simulated or planned.
3. Open a focused issue or describe the intended change before broad refactoring.

## Non-negotiable engineering rules

- Keep safety-critical state transitions deterministic.
- Do not allow an LLM to establish identity, physical task completion, emergency clearance or authorization.
- Preserve the distinction between child-reported, parent-verified, sensor-verified, duration-elapsed and unverified outcomes.
- Do not log raw child utterances, transcripts or audio payloads.
- Keep secrets, local databases, backups and provisioning URIs out of Git.
- Do not present simulator behavior as physical hardware behavior.
- Preserve the household-local v1 boundary unless scope is explicitly reviewed.

## Development workflow

- Use a focused branch for each change.
- Keep changes small and explain the user-visible or architectural impact.
- Add regression tests for behavior changes.
- Update the relevant documentation when routes, configuration, state transitions or operational behavior change.
- Avoid committing generated build output, local data or credentials.

## Validation

Run relevant checks before submitting:

```bash
uv run ruff check .
uv run mypy backend tests scripts
uv run pytest
npm --prefix frontend test
npm --prefix frontend run build
```

Report commands that were not run and tests that were skipped. Do not claim a clean result without the output.

## Pull request checklist

- [ ] Scope is focused and explained.
- [ ] Safety and privacy boundaries are preserved.
- [ ] Tests cover the changed behavior.
- [ ] Documentation is updated.
- [ ] No credentials, database files, audio captures or private data are included.
- [ ] Simulator and physical-device behavior are clearly distinguished.
- [ ] Limitations and unverified behavior are disclosed.
