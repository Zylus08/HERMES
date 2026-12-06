# M4.6 live execution architecture and capability registry

## Scopes

| Scope | Entry point and effect |
|---|---|
| `MOCK` | Existing isolated Chromium fixtures, synthetic facts, and mock receipt verification. |
| `LIVE_READ_ONLY` | Bounded, credentialless public URL resolution and official ATS listing GETs. Direct public ATS processing remains read-only. |
| `LIVE_PREPARE` | Explicit active tenant capability. Credentialless GET of exact listing and form, then local matching, field resolution, and encrypted review. |
| `LIVE_SUPERVISED_SUBMIT` | A separately permitted tenant scope plus owner consent to the exact reviewed manifest and the full outbound transfer. |
| `LIVE_BATCH_AUTHORIZED` | Separately permitted tenant batch operations plus a bounded owner grant for the exact reviewed applications, role categories, profile revision, PDFs, score threshold, answer categories, destinations and expiry. |

Real application scopes are opt-in. `live-capability list` shows the enrolled registry. The initial registry contains no genuine write-capable destinations. `live-capability register … --confirm PERMISSION-REVIEWED` is an operator assertion that an independently reviewed permission record exists. An entry can expire or be revoked. No real-write capabilities are inferred for Greenhouse, Lever or Ashby from the documented public read API. [Greenhouse Job Board API](https://docs.greenhouse.io/job-board.html) · [Lever Postings API](https://github.com/lever/postings-api) · [Ashby submission permissions](https://developers.ashbyhq.com/reference/applicationformsubmit)

## Supported tenant contract

The `tenant-static` adapter supports one accessible, credentialless HTML form on a consenting, custom HTTPS careers tenant. It is an actual network transport with a strict supported surface. The validated tenant provides exact listing, form, and multipart POST URLs on one public domain. Each registered posting has a stable job identity, explicit availability and hard requirements, a matching form title, one submit control and exact reviewed labels and input kinds. Only enrolled text, email, phone, URL, numeric/date, textarea, stable hidden constants and one verified PDF control are eligible. The live helper never opens a browser or runs any page JS. It cannot support cookies, MFA, CAPTCHA, CSRF/session tokens, autosave, dynamic or multi-step forms, redirected submissions, randomized field ownership, or undeclared controls. Those paths remain manual. The Chromium fixture runtime is separate and retains its existing sandbox boundaries.

The POST response must contain one visible contract-specified `<output>` with the same `data-job-id` and the tenant reference format. The response is recorded with its hash and status. Two hundred without that evidence is `SUBMITTED_UNVERIFIED`. Timeouts, 5xx, redirects after POST, and interrupted admissions can become `SUBMISSION_AMBIGUOUS`. Neither path admits a repeat. A real tenant’s reference convention must be verified independently in that tenant before its record can be considered operationally proven.

| Capability identity field | Required evidence |
|---|---|
| Platform, exact employer and canonical posting | Independently identified tenant plus unique job ID and exact listing URL. |
| Allowed domain, form and submission paths | Same public HTTPS hostname and exact paths, including functional query parameters. |
| Permitted operations, evidence and restrictions | Dated reference for the permission scope and applicable limitations. Public visibility and an owner approval are insufficient alone. |
| Supported workflow | Open listing and reviewed HTML form, exact field kinds and labels, valid résumé rules and hard eligibility constraints. |
| Receipt verification | Verified response status, documented job-bound reference element and tenant reference format. |
| Expiration and revocation | Time-bounded operator record, revisited when tenant behavior changes. Revocation denies new local admissions. |

## Persistence and the commit point

The `live_*` SQLite tables coexist with M4 without changing its schema version or reusing synthetic authorization. Capability data, reviews, owner grants and receipt data are DPAPI-protected. Local events and canonical attempt tombstones survive restarts. Save a fresh review, compare the form and the candidate revision again at execution, then consume the owner grant and insert the attempt in one write transaction. The global worker lock serializes local runs across both namespaces. Revocation and emergency stop are checked at admission. An operation admitted just before a stop can already be in flight, and the external ATS provides no distributed exactly-once guarantee here.

## Verification separation

M4.6 exercises this wire contract with an independent in-process test transport that validates the multipart payload and generates or withholds a response. It never sends artificial data to an external tenant. DNS privacy, public ATS reads and a genuine model endpoint diagnostic are measured separately. The contract tests establish the implementation and safety logic. A consenting outside tenant, its verified authorized static workflow, an owner-approved real profile and a single explicit application remain prerequisites for genuine verification.
