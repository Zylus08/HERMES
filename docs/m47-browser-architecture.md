# M4.7 browser-native architecture correction

The browser operator is the primary application workflow. The static tenant integration from M4.6 remains a separate transport with its own capability records, scopes, and command paths. Every resolved posting can produce a local checklist even when no browser write is permitted. The owner can review it, export the selected approved PDF, open the public applicant URL in their ordinary browser and record an owner-reported confirmation.

```mermaid
flowchart TD
    Links[Owner's multiline links] --> Intake[Resolve publication and create local checklist]
    Intake --> Capability{Current browser capability}
    Capability -->|L0 or L1| Manual[Local review and manual handoff]
    Capability -->|L2 or L3 available| Observe[Guarded, visible Chromium inspection]
    Observe --> Review[Verified action plan and exact digest]
    Review -->|Fill consent| Fill[Populate approved fields with no network egress]
    Fill -->|Unknown or sensitive action| Manual
    Fill -->|Separate submission consent| Gate[Match native request to approved values and file hash]
    Gate --> Attempt[Persist one admission before the tenant POST]
    Attempt --> Evidence[Verify job-bound reference or record uncertainty]
    Static[M4.6 optional static transport] --> Attempt
```

## Capability ladder

| Level | Scope |
|---|---|
| L0 | Public opportunity resolution and official listing extraction. Public availability evidence and role requirements can be incomplete. |
| L1 | Local readiness, role résumé selection, verified fact checklist, short fact-backed draft and job-scoped reviewed answers. No candidate data egress. |
| L2 | A documented reviewed destination, supported DOM and explicit owner fill approval. Populate in guarded Chromium, inspect validation and hand off remaining actions. Browser-controlled candidate transfers are disabled in this stage. |
| L3 | Verified supported native form action, permission for the destination, complete fields and separate exact-manifest owner consent. Admit a single actual browser-created multipart request after validating body and destination. |

Negotiation shows the highest level potentially available from the current owner profile and registered permission. It does not convert that registry entry into live verification. A published job is never automatically authorized. Closed opportunities and authentication requirements are tracked independently of peer jobs. The owner can still use the checklist after a failed inspection.

## Browser and egress boundaries

Use Playwright Chromium with its sandbox, a fresh offline context and application-specific tab, disabled service workers and WebSockets, no downloads, and no browser DNS, QUIC or unproxied WebRTC UDP. An exact-URL bridge proxies reviewed same-origin document/script/style GETs using pinned HTTPS before population. Third-party destinations, arbitrary redirects, new frames, background API requests, and unexpected form actions are rejected. The bridge preserves any origin CSP and adds its own policy. No site JavaScript is called directly by a model or granted shell/network capabilities.

After fill consent, the bridge freezes outward reads and retains only data-free responses already inspected. The page can render local controls and validation. Autosave and intermediate POSTs are denied. At the final click a separately approved router checks the **actual** document-navigation multipart fields and PDF hash and only then requests atomic admission. The application POST URL is obtained from the observed native form and revalidated on the reviewed origin. It is never supplied as a configuration value for the ordinary applicant path. The bridge does not forward redirect destinations or accept a generic HTTP success as a receipt.

The DOM engine reuses M4 perception, the grounded resolver, and typed field actions. It supports reviewed controls and conditional visibility. It navigates approved GET-only steps without putting candidate values into navigation requests. Multi-step forms with early candidate POSTs, authenticated cross-origin SSO, native MFA challenges, AJAX submit, opaque frames and site-specific scripted writes remain manual until an adapter and permission are independently verified. Browser kind and validation support are bounded, and a newly exposed or changed required field can invalidate approval.

## Session and evidence boundaries

HERMES starts no personal-browser context and imports none of the owner’s unrelated cookies. A DPAPI-sealed, app-bound workspace checkpoint can restore allowlisted Secure/HttpOnly cookies from an explicitly compiled owner navigation flow. Expiration, revocation, restart and emergency stop have separate tests. The visible UI allows a human to use the reviewed same-origin authentication navigation. Password/OTP POSTs and genuine CAPTCHA/MFA flows are not automated. For these use the official manual browser path. Session revocation prevents local reuse and revokes local approval. It does not remotely sign the owner out of the provider.

Browser and static transport ledgers mutually check earlier known canonical attempts. The browser ledger reserves an attempt before the only forwarded POST. Crashes after admission, ambiguous responses and previous owner-reported manual attempts are never blindly retried. Owner-supplied manual evidence is encrypted, displayed as `OWNER_REPORTED` and kept distinct from independently verified browser evidence.

## Model scope

Provider configuration supports OpenAI-compatible endpoints, Groq’s and Gemini’s official compatibility endpoints, Ollama, and offline fallback. Deterministic decisions remain the default. The configured field classifier can refine a constrained category using only short local control hints. The model receives no real candidate facts or documents, and its output can neither invent an answer nor authorize a browser action. The local open-ended draft is derived only from verified skills and is for owner review. Requirement interpretation and long-form AI drafting need separate evidence before the main operator uses them.
