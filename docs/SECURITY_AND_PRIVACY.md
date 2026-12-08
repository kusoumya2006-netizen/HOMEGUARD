# Security and Privacy

## Security posture

Security controls are present in the codebase, but the project is not production-hardened or safety-certified. Review this document as an implementation overview, not a security audit or guarantee.

## Authentication and sessions

The authentication router provides login/logout, current-session lookup, account management, step-up verification and TOTP enrollment/confirmation/disable/cancel routes. Password hashing uses Argon2 through the security layer. Session handling uses authenticated cookies and CSRF controls for state-changing requests.

TOTP enrollment uses a pending enrollment flow: a provisioning URI and manual secret are returned for the authenticated account's setup, and enrollment is not active until a valid code is confirmed. Treat provisioning material as a secret. Never paste it into a ticket, screenshot, chat or log. Browser-level QR enrollment must be regression-tested before describing the user experience as verified.

## Authorization

The RBAC layer defines eight permission domains:

- arrival confirmation;
- routine modification;
- step skip/verification;
- pause/resume;
- emergency acknowledgement;
- emergency clearance;
- account/security;
- backup/recovery.

Caregiver permissions are policy-controlled and default-denied. Sensitive domains require step-up re-authentication according to the implementation. Account removal is a privileged operation with safeguards such as preventing removal of the final administrator and revoking sessions.

## Data at rest

The persistence connection factory requires an active SQLCipher cipher version and refuses an unencrypted SQLite fallback. Key-provider abstractions and development key-provider behavior exist. A production OS-backed key provider and secure deployment provisioning still need platform-specific validation.

Local database, backup, staging and key material directories must remain outside version control. The repository's `.gitignore` excludes local development data and common secret/artifact paths; contributors must still inspect staged changes before committing.

## Audio, transcripts and logs

The design prohibits logging raw child utterances, ASR transcripts, prompts containing child speech and audio payloads. Audio buffers and privacy cleanup have dedicated implementation and tests. Current application composition uses simulated speech/audio providers, so real microphone capture, OS audio permissions, device indicators and deployed transcript lifecycle require separate verification.

## Events and audit

The authenticated SSE event layer allows a constrained set of event types and filters forbidden sensitive payload keys, including credentials, TOTP secret fields, transcripts, utterances and raw audio. Audit records support accountability, but application-level append-only behavior should not be described as tamper-proof against an attacker with direct access to the underlying database and key material.

## Threat-model notes

| Threat | Relevant control / remaining concern |
|---|---|
| Unauthorized dashboard access | Password hashing, sessions, CSRF and RBAC; deployment and credential practices remain important |
| Caregiver overreach | Fail-closed permission matrix and explicit caregiver policy |
| Secret disclosure | Secret-free diagnostics/logging rules; provisioning URI and manual key must be protected in UI and support workflows |
| Database disclosure | SQLCipher-backed persistence; production key custody remains a deployment gate |
| False completion claim | Explicit verification provenance and strict sensor mapping |
| False identity claim | Door event and child self-report are kept separate from parent confirmation |
| Storage failure | Degraded/recovery states; operational recovery needs careful testing |
| Physical device spoofing/failure | No verified physical hardware adapter is currently established |

## Operational rules

- Never commit `.env`, real credentials, database files, backup archives, TOTP secrets or provisioning URIs.
- Never log raw child speech, transcripts or audio.
- Do not use development simulator routes as a production control interface.
- Do not expose the local development server publicly.
- Rotate any TOTP enrollment secret that has been exposed.
