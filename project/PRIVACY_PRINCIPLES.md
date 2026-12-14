# Privacy Principles — HOMEGUARD AI

> **Status:** Reconstructed privacy constraints from prior project decisions. Review against the current implementation and applicable legal requirements before deployment.

## 1. Local-first boundary

- v1 is scoped to a home-LAN experience.
- No external communication or cloud-dependent control path is included in v1.
- Any proposed external connection requires an explicit scope, privacy, security, and product decision.

## 2. Child audio and transcript handling

The following must never be written to application logs:
- Raw child utterances.
- ASR transcripts.
- Prompts containing child speech.
- Audio payloads.

The intended speech path is local and transient. Do not introduce persistence, analytics, telemetry, crash reporting, or debugging output that captures these sensitive contents.

## 3. Retention and privacy modes

The project discussions established:
- Transcript TTL/purge options.
- Zero-Transcript Privacy Mode.

The precise retention choices, defaults, and user-facing descriptions must match the current implementation. Do not promise a retention period or deletion guarantee that has not been verified.

## 4. Access and accountability

- Parent authentication and role-based access controls protect parent-facing actions.
- Sensitive actions should be auditable without copying child speech or audio into audit records.
- Audit records should capture necessary event metadata and action provenance, not raw conversational content.

## 5. Demo and test data

- Experience Centre demo data must remain isolated and ephemeral.
- Test fixtures must not contain real child speech or identifiable household content.
- Simulator data must be clearly distinguished from real household events.

## 6. Privacy review checklist

Before adding a feature, ask:
1. Does it send data outside the home LAN?
2. Does it store or log child speech, transcripts, prompts, or audio?
3. Does it introduce a new identity or profiling inference?
4. Does it change retention, deletion, or backup behaviour?
5. Does it expand who can access household data?
6. Can the feature work without collecting more data?

Any affirmative answer requires documented review before implementation.

## 7. Claims discipline

Do not claim legal compliance, complete privacy, zero data retention, or production-grade security solely from the architecture description. Verify actual data flows, logs, storage, backups, dependencies, and deployment configuration.
