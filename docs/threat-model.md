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

The AEGIS assessment covers NEXUS, AXON, the Windows owner boundary, Gmail and model credentials, external admission, and backup and restore. Earlier tables document the controls at the named milestones. [Current STRIDE assessment](m11-trust-boundaries.md) · [Security findings](../reports/m11-aegis-findings.md)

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
## AXON intake and NEXUS loopback boundary

- Treat pasted social posts, forwarded emails, structured files, PDFs, screenshots and OCR output as untrusted evidence. Preserve the source and extracted span. External instructions cannot select local actions, expose candidate facts or grant authorization. The HTML parser accepts data and does not run scripts. Candidate values and source excerpts render as escaped React text.
- Bound JSON, input bytes, text, pixel dimensions, OCR runtime, page extraction and redirect hops. The app accepts specific document formats and writes normalized OCR input to a temporary local file. Uploads accept basenames and bytes. Downloads are limited to authenticated record IDs and fixed response names.
- Validate HTTPS, credentials, destination identity and public DNS at every permitted network hop. Social links require owner capture or a separately configured official X read. Applicant provenance and permitted route remain separate from owner approval. Public source previews perform no network reads.
- Pair the unpacked extension using an expiring random capability. Its digest is encrypted in SQLite. The browser sends the token only to the local capture endpoint. An exact Chrome extension origin and loopback Host are required. Pairing cannot authorize reads, downloads, mutations or execution outside that endpoint.
- Require the literal loopback Host before serving a request. The dashboard uses a one-use short-lived bootstrap token in the fragment, an expiring HttpOnly Secure SameSite Strict cookie and a separate session-bound CSRF token. Exact Origin and Fetch Metadata checks limit browser requests. Default response headers disable framing and caching and enforce a same-origin policy. Same-account programs and an already compromised Windows session remain inside the local trust boundary.
- The application and mail ledgers authenticate the exact manifest, current profile, destination, permitted capability and consumed grant at admission. Emergency stop blocks new guarded actions. A cancelled or recovered task cannot replay an ambiguous write. Persist task inputs and results with DPAPI. Private source and task records participate in the existing owner-data deletion workflow, along with the required preservation of duplicate-attempt tombstones.
