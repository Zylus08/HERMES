# Production workflow and intervention coverage

Browser evidence uses the bundled React frontend in Windows Chromium with disposable databases and fictional input. Production API evidence uses the same FastAPI routes. Controlled providers are independent test implementations. The [final transcript](m11-final-regression.txt) and [screenshots](m11-browser/) are the execution evidence.

## Interventions

**Full lifecycle coverage is incomplete.** Each row considers presentation, supporting evidence, actions, authority, resolution or deferral, persistence, restart and stale-state handling. A focused browser check is identified below. No category is counted as fully certified across all those dimensions.

| Requested category | Actual backend or state | Evidence exercised | Remaining dashboard verification |
|---|---|---|---|
| Unknown screening | `screening` pending question | Production browser opens scope review, records an answer, and resumes controlled browser preparation. | Rejection, restart and stale manifest in the same UI journey. |
| Sensitive screening | `screening` protected question | AEGIS browser verifies only the supported owner-managed decision appears, records it and checks the row disappears. | Restart with the same decision and altered context across portals. |
| Eligibility uncertainty | Application human-input/blocked state or opportunity review reason | Frozen candidate evaluation and independently authored controlled requirement cases. | Full resolution and approval drift through the production UI. |
| Employer ambiguity | Pending AXON opportunity review | AEGIS browser sees a fictional unresolved source, defers and reloads. | Corrected commit, restart and conflicting evidence. |
| Opportunity ambiguity | Pending AXON opportunity review | Mixed browser walkthrough opens opportunity detail and owner-assisted review. | Every reason and a complete stale correction lifecycle. |
| Missing documents | Application blocked or human-input state and Candidate Intelligence | Controlled application/candidate fixtures verify prerequisites and protected staging. | Inbox appearance, exact remediation with reviewed document and renewed grant. |
| Authentication checkpoints | `AUTHENTICATION_REQUIRED` | Controlled native and complex applications reach a manual intervention. | Production dashboard handoff across restart and stale login. |
| Communication association | `mail` association needs review | Controlled Sentinel/Gmail fixtures and production Communications navigation. | Browser confirm/reject/unrelated paths and persistence for uncertain association. |
| Deadline ambiguity | `deadline` from unresolved date evidence | Production browser reviews a date and checks the saved value. | Defer and restart with later changing source evidence. |
| Unverified recipient | Draft preparation or validation refusal and contacts view | Controlled Gmail/Liaison checks, with exact reviewed message in browser. | Dedicated dashboard intervention and unverified-to-approved recipient lifecycle. |
| Stale approval | Application approval-required or reprepare state, or mail draft digest mismatch | Contract tests invalidate altered profile, form, message or approval. | Browser rejection and replacement for each stale dimension. |
| Ambiguous application submission | `SUBMISSION_AMBIGUOUS` | Controlled crash, uncertain receipt and no-repeat tests. Production browser inspects recorded evidence on controlled path. | Independent browser journey for uncertain receipt, persistent inbox and rejected reconciliation. |
| Ambiguous email send | `mail-send`, `SEND_AMBIGUOUS` or `SENT_UNVERIFIED` | Controlled Gmail receives one send. Production view exposes a reconciliation intervention linked to the draft. | Full browser presentation, no-blind-retry behavior and repeat reconciliation across restart. |

Additional implemented intervention states include blocked and retryable applications. Dashboard actions use backend-enforced guards. The intervention table combines underlying states when a requested category is expressed as a reason instead of a distinct row type. [View construction](../hermes/nexus_views.py) · [Dashboard controls](../frontend/src/applications.tsx) · [Production walkthrough](../tests/test_m910_journey.py)

## Production browser and app workflow matrix

| Workflow | Observed on actual bundle or contract | Coverage |
|---|---|---|
| Mission Control, empty database and bootstrap | Empty production view, primary navigation, one-use API bootstrap, session expiry/logout | Representative browser and API |
| Partially configured owner and unavailable integrations | Empty/partial UI, health and settings, credential-free private view and guarded provider settings | Configuration failures only partly exercised through UI |
| Browser capture and bad pairing | Unpacked Chromium captured selected visible content. API verified expiry, revocation, replay/scope and foreign origin denial. | Browser happy path plus API defensive coverage |
| Intake, extraction and review | Merged 18 fictional inputs into 19 opportunities and verified selected import and its outcome view. | Browser, with correction and stale combinations partial |
| Opportunities and Applications | Filtering, search, exact record views, manual handoff, controlled preparation and receipt evidence | Representative browser |
| Authorization and execution | Exact controlled application and mail confirmations, verified outcomes, synthetic-only fixtures | Browser and controlled services |
| Batch selection and actions | Intake batch selection and import, backend task and permission fixtures | All batch actions and extended failure states incomplete |
| Interventions | Unknown and sensitive screening, opportunity deferral and deadline review | See category-by-category table |
| Candidate Intelligence | Extract evidence, limit unapproved facts, verify selections, observe candidate revision | Browser, with partial conflict and document-role combinations |
| Communications | Exact draft review, send approval, controlled send and reconciliation | Browser, with the ambiguous send journey incomplete |
| Discovery | Controlled openings on production dashboard and fixture watch contract | Representative browser |
| Deadlines | Review date and persisted display | Representative browser |
| Analytics | Counts and denominators on fictional ledger with production navigation | Representative browser |
| System Health and Settings | Worker status, pairing, stop/clear flow, protected bootstrapping | Browser and production API |
| Shutdown and restart | Authenticated shutdown in disposable wheel, launcher restarts, interrupted work and backup tests | Windows runtime, with partial browser shutdown/restart coverage |
| Responsive, keyboard and focus | 1440 × 960 and 390 × 844, keyboard opens and dismisses search, query receives focus, and primary button contrast meets 4.5:1 | Screen reader and complete contrast audit remain open |
| Errors, page labels and privacy | Representative browser captures uncaught errors, controlled outcomes and labels, no credential value in checked views | Full loading/error states and whole-data disclosure validation incomplete |

Images were captured using Playwright from the production bundle. [Empty](m11-browser/nexus-aegis-empty.png) · [Sensitive screening](m11-browser/nexus-aegis-sensitive.png) · [Mobile health](m11-browser/nexus-aegis-mobile-health.png) · [Intake](m11-browser/nexus-intake.png) · [Mixed workflow](m11-browser/nexus-mixed-workflow.png) · [Application](m11-browser/nexus-application.png) · [Mission Control](m11-browser/nexus-mission-control.png) · [Mobile navigation](m11-browser/nexus-mobile.png)
