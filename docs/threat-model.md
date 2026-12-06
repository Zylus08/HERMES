# HERMES threat model

## Assets, actors and trust boundaries

Verified candidate claims, staged source documents, uploaded résumés, authorization grants, browser state, application history and evidentiary records belong to the local owner. External ATS responses, document files, form labels, form actions, job text and future model outputs are untrusted. Browser and document parsers run with local account privileges. Malware already running as this Windows user can access data available to that user.

```mermaid
flowchart LR
  Owner --> CLI
  CLI --> SQLite[(SQLite / Windows DPAPI)]
  CLI --> Public[Fixed public HTTPS read APIs]
  CLI --> Chromium[Ephemeral Chromium]
  Chromium --> Router[In-process synthetic route and receipt handler]
  Router --> SQLite
```

| Threat | M0–M3 mitigation | Residual risk or gate |
|---|---|---|
| Credential theft and session theft | No stored external credentials or live sessions. Windows user-bound DPAPI for candidate content. Fresh Chromium context and default-deny synthetic URL routing. | Credentials or persistent sessions require Credential Manager, lifecycle controls, least privilege and revocation. Back up the local account and protect the workstation. |
| Malicious URLs, SSRF, rebinding, unsafe redirects | Strict HTTPS canonical shapes, exact allowlists, rejection of secrets, IP literals and encoded path tricks. Public HTTP pins a DNS-validated global IP while preserving hostname verification and revalidates allowed HTTPS redirects. Nonmatching browser destinations and methods are aborted. | Custom portals, arbitrary redirects, proxies and live browser traffic require a separate reviewed egress design. |
| Prompt injection and arbitrary tool use | Job text and labels are data. Local exact semantic aliases and typed field actions. No model, shell or page-derived script invocation. | Future model outputs must stay separate from typed, constrained action handling. Mark trusted provenance and sanitize evidence. |
| Malicious files and downloads | Bounded staging, page and archive limits, registered résumé hashes, in-memory fixture uploads, browser downloads disabled. | Parser vulnerabilities remain possible. Future document sandboxing, malware scanning and format-level inspection need policy and tests. |
| PII leakage and sensitive logs | Candidate facts, staging and attempts are DPAPI-encrypted; no raw screenshots or answer logs. Public reads only carry canonical job identifiers. Fixture posts stay in process. | Owner-selected source files and any exported data require OS protection. Evidence retention and key-loss recovery should be reviewed before real application use. |
| Unauthorized actions and duplicate applications | Authorized batch, checks on scope, mode, expiry, revocation, emergency stop and usage count. Atomic unique attempt and route guard. Positive job- and attempt-specific receipt verification. | The admitted action cannot be recalled. Read-only output does not prove genuine form support. |
| Cross-session leakage and platform restrictions | Ephemeral synthetic browser contexts with no credential entry. Authentication, MFA and CAPTCHA are intervention states. No employer-side writes. | A permitted live pilot needs employer scope, reviewed terms, dedicated account profile and logout/revocation tests. |
| Browser-extension abuse, model exposure, mail and social misuse | These channels have no permission or implementation in this slice. | Require extension origin/channel validation and minimal manifest permissions, provider data disclosure, OAuth scope review and authorized recipient correlation. |

## Evidence and operations

Never dump applicant bodies into diagnostic logs. Store redacted evidence as IDs, event types and timestamps. Pause on ambiguous confirmation, challenge pages, unknown mandatory fields and sensitive declarations. Preserve a tombstone for every reserved attempt. Invalidate permissions and stop execution before investigating a suspected local compromise. Live writes require an identified consenting test tenant, an owner authorization reference and verified site permission.
