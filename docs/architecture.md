# HERMES architecture

The first deliverable is a Windows-first Python 3.12 CLI with SQLite and Playwright. The CLI avoids a listening socket during development. FastAPI and React can consume the application service when Mission Control is due. Explicit workflow transitions and SQLite transactions are enough for this single-worker slice. SQLAlchemy, Alembic, semantic models and external inference can be evaluated against later needs.

## Components and boundaries

| Component | Responsibility in M0–M3 | Subsequent work |
|---|---|---|
| SCOUT | Normalize and ingest a query-free canonical URL; route official ATS URLs to fixed public read APIs | Resolve approved employer aliases and browser extension input |
| ANALYST | Extract structured jobs, distinguish positive publication evidence from unknown, restricted and retryable responses | Independently corroborate live form availability and interpret requirements |
| MATCHER | Check typed hard requirements against verified facts, report uncertainty and apply weighted scoring | Interpret natural-language requirements and add offline semantic scoring |
| SCRIBE | Use candidate-approved role-specific résumé and exact reviewed screening answers | Ground personalized documents and contextual equivalence in reviewed facts |
| OPERATOR | Chromium DOM inspection, typed form actions, file upload, multi-page fixture navigation and policy-gated mock submit | Add permitted live adapter actions with user-assisted checkpoints |
| AUDITOR | Atomic grant check and use, state/event history, duplicate protection, reconciliation and redacted evidence | Integrate independent recipient evidence and retention jobs |
| HUNTER, LIAISON | Design interfaces in M0 | Implement in M8–M9 and M11 |

`CandidateProfile` is a versioned set of `Fact`, `ScreeningAnswer` and `Resume` references. Each fact carries UUID, typed value, source, verification, time, sensitivity and context. Document extraction creates a staging revision. A profile import is an explicit owner review action; stale imports and duplicate conflicting verified facts fail. The mock command creates its own synthetic profile; candidate profile and asset data are encrypted using Windows DPAPI. `Job` carries an ATS identity, title, employer or board identifier, requirements, description and availability. `Match` carries scoring, blockers, missing inputs and fact IDs. The opportunity URL excludes tracking parameters and fragments. Live publication from a documented feed says only that a posting is listed.

The browser adapter boundary returns structured availability, job and field observations, supports allowlisted next-step actions, prepares a manifest, and separates `submit` from generic field actions. A positive confirmation must be attributable to the job, submit attempt and fixture receipt. A future live adapter needs a site-specific evidence extractor, recovery method and positive navigation and access-control tests before enablement.

## State and authorization

```mermaid
stateDiagram-v2
  QUEUED --> VALIDATING_URL
  VALIDATING_URL --> PLATFORM_DETECTED
  PLATFORM_DETECTED --> JOB_EXTRACTED
  JOB_EXTRACTED --> ELIGIBILITY_CHECKED
  ELIGIBILITY_CHECKED --> PROFILE_MATCHED
  PROFILE_MATCHED --> APPLICATION_PREPARED
  APPLICATION_PREPARED --> FORM_DISCOVERED
  FORM_DISCOVERED --> FORM_IN_PROGRESS
  FORM_IN_PROGRESS --> FORM_COMPLETED
  FORM_IN_PROGRESS --> HUMAN_INPUT_REQUIRED
  FORM_COMPLETED --> APPROVAL_REQUIRED
  FORM_COMPLETED --> READY_TO_SUBMIT
  READY_TO_SUBMIT --> SUBMISSION_IN_PROGRESS
  SUBMISSION_IN_PROGRESS --> SUBMITTED_UNVERIFIED
  SUBMISSION_IN_PROGRESS --> SUBMISSION_AMBIGUOUS
  SUBMITTED_UNVERIFIED --> SUBMISSION_VERIFIED
  SUBMITTED_UNVERIFIED --> SUBMISSION_AMBIGUOUS
```

Other exits include authentication required, closed, ineligible, blocked, unsupported, retryable and terminal failure, and cancelled. A worker serializes a database with an OS file lock. Read/form-preparation checkpoints may restart from the canonical URL. A durable attempt prevents a second submit across crashes. Emergency stop, cancellation and revocation participate in the same SQLite reservation transaction as grant validation. A request already admitted at that boundary can complete during a concurrent stop. The submit request is consumed locally at most once. Confirmation loss triggers reconciliation against the independent mock receipt. Missing receipt stays ambiguous and is reviewed manually. Retryable availability and browser preparation errors use bounded exponential backoff.

| Mode | Behavior |
|---|---|
| COPILOT | Prepare the fixture manifest and stop at form completion. A real interactive handoff is deferred. |
| SUPERVISED | Default. A short-lived approval is tied to one application and the exact prepared manifest. Reconstruct and compare the manifest before submission. |
| AUTONOMOUS | An expiring, revocable grant carries one batch, exact domains, role categories, minimum score, approved résumés, allowed answer categories and maximum count. Current submission capability is synthetic only. |

The prepared manifest binds the profile revision, résumé content hash, authorized answer values and provenance, job and rendered field definitions. Audit listings expose stable codes, job metadata and IDs. Submitted answer values are preserved in the encrypted attempt record. Receipt evidence is PII-minimized. Retention for future real application data requires a deletion policy that preserves the minimum duplicate-prevention tombstone.

## Current AEGIS boundary

The owner dashboard uses an authenticated loopback API. The unpacked extension has a separate capture-only capability. The external browser, configured provider, source readers and Gmail each have their own destination policy. The task worker persists external admission and completion separately so an interrupted attempt can be reconciled. [Current data flows and trust boundaries](m11-trust-boundaries.md)
