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
## M7–M8 communication and discovery controls

| Threat | Enforcement and verification boundary |
|---|---|
| OAuth token theft or cross-account mailbox leakage | Desktop loopback OAuth requires state and PKCE. Access uses fixed Google origins and a verified account. The connector seals credentials with DPAPI and scopes messages, drafts and grants by account. Disconnection revokes local grants and can revoke Google access. |
| Malicious mail, phishing and attachment execution | Mail is untrusted text. Classification receives bounded content, ignores quoted conversations as primary evidence and flags sensitive phishing patterns. Attachments remain metadata. Outbound PDFs require explicit selection and exact reviewed hashes. |
| Recipient substitution, unintended sends and duplicate delivery | The contact registry uses exact owner-provided or reviewed public addresses. The separate communication grant binds recipients, content, attachment hashes, revision, account, expiration and maximum sends. Durable admission and a stable Message-ID support reconciliation after response loss. |
| Excessive outreach or unwanted contact | Review-only follow-up recommendations use submission timing, replies, previous admissions, lifecycle state and contact suppression. Explicit Gmail send approval is required for each exact message under a bounded grant. |
| Employer impersonation or fabricated listings | Employer identity and sources have reviewed provenance. Ranking uses published records tied to exact endorsed boards, source health and verified candidate facts. Weak or conflicting email associations go to owner review. |
| Discovery SSRF, restricted sites and abusive polling | HTTPS destinations are sanitized and DNS is checked and pinned. Cross-host redirects from a source are rejected. Public HTML observes robots directives and exact hosts. Watchlists require explicit enrollment and use bounded requests, caching and backoff. |
| Stale opportunity facts or approvals | Source changes refresh local evidence and invalidate affected unadmitted browser and email approvals. A source failure leaves older publication evidence stale until refreshed. |

The independent test services exercised these paths with fictional data. Current external evidence is limited to public job-board reads. [Communication guide](m7-communications.md) · [Discovery guide](m8-discovery.md) · [Evaluation](../reports/m78-evaluation.md)
