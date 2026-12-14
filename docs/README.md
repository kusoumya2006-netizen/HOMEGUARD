# HOMEGUARD AI Documentation

This index groups the project documentation by the task it supports. Start with the setup guide if you are running the project, or the architecture and system design documents if you are reviewing its implementation.

## Getting started and demonstration

| Document | Purpose |
|---|---|
| [Setup Guide](SETUP_GUIDE.md) | Install dependencies, configure local development, initialize an account, and troubleshoot. |
| [Client Demo Guide](CLIENT_DEMO_GUIDE.md) | Walk through the simulator-backed software demonstration. |
| [Technical Handover](TECHNICAL_HANDOVER.md) | Engineering handover and operational reference. |
| [Contributing](CONTRIBUTING.md) | Development and contribution expectations. |

## Architecture and behavior

| Document | Purpose |
|---|---|
| [Architecture](ARCHITECTURE.md) | Components, trust boundaries, and data flow. |
| [System Design](SYSTEM_DESIGN.md) | Application services, deterministic control, persistence, and failure handling. |
| [State Machines](STATE_MACHINES.md) | Arrival, routine, Help, and Emergency state semantics. |
| [Database Concurrency](DATABASE_CONCURRENCY.md) | Database writer coordination, lock hierarchy, and concurrency rules. |
| [Recovery and Backup](RECOVERY_AND_BACKUP.md) | Backup, restore, and recovery behavior. |

## API, security, and integrations

| Document | Purpose |
|---|---|
| [API Reference](API_REFERENCE.md) | Implemented API route groups and endpoint inventory. |
| [Security and Privacy](SECURITY_AND_PRIVACY.md) | Authentication, authorization, encryption, logging, and data lifecycle. |
| [Hardware Integration](HARDWARE_INTEGRATION.md) | Hardware adapter boundaries and current integration status. |
| [Client API Requirements](CLIENT_API_REQUIREMENTS.md) | External device/API information required from the client. |
| [Client Integration Checklist](CLIENT_INTEGRATION_CHECKLIST.md) | Dependencies and readiness checklist for physical integrations. |

## Verification and release

| Document | Purpose |
|---|---|
| [Testing](TESTING.md) | Test structure, commands, and verification guidance. |
| [Final Verification Report](FINAL_VERIFICATION_REPORT.md) | Recorded v1 verification results and scope. |
| [Final Acceptance Report](FINAL_ACCEPTANCE_REPORT.md) | Software demonstration audit, acceptance results, and limitations. |
| [Project Release Status](PROJECT_RELEASE_STATUS.md) | Release classification and outstanding gates. |
| [Limitations and Roadmap](LIMITATIONS.md) | Known limitations and future work. |
| [Incident Report](INCIDENT_REPORT.md) | Recorded incident analysis and remediation. |

## Documentation conventions

- **Implemented** means the behavior exists in the software.
- **Simulator-only** means the workflow is exercised using software-generated events, not physical devices.
- **Pending / not verified** means the required external hardware, credentials, deployment setup, or validation evidence is not available.
- Test results are dated evidence from the relevant verification report; they should not be read as a guarantee that a fresh checkout will pass without environment setup.
