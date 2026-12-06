# M4.6 operational gap audit

The baseline was `abedbd85a7c393b029e7b8213235148f806c8e59`, with implementation at `d4869c63004b61dcbd89406aecdb653a8028ffa7`. The working tree was clean. A fresh Gravitas run passed all 50 tests. The M4 benchmark source and evidence were inspected for scope and denominators. They describe synthetic results, and M4.6 concentrates its new evidence on the operational boundary. [Baseline output](../reports/m46-baseline-output.txt) · [M4 evaluation](../reports/m4-evaluation.md)

## Source audit and dispositions

| Boundary | Baseline restriction and classification | M4.6 disposition |
|---|---|---|
| URL admission and canonical identity | `ingestion.normalize` stripped all query values and recognized only selected hosted patterns. Missing implementation. | `resolver.sanitize` strips known tracking, preserves other parameters and rejects obvious credentials. Greenhouse embed and canonical aliases share a posting key. Exact live tenant identity is independent of a pasted redirect. |
| Destination and DNS | `security.checked_url`, `public_ip` and pinned HTTPS rejected private/reserved links and only official APIs were read. Essential security plus a development restriction. | Explicit public resolution revalidates every destination and DNS answer, limits redirects and honors HTTP errors. An authorized tenant transport requires exact same-origin paths, hostname-validated TLS and public DNS pinning. |
| ATS detection and current listings | `adapters.ADAPTERS` reads documented public ATS APIs, then `engine.Engine` reports genuine form execution disabled. Valid scope restriction and missing write implementation. | Keep existing public ATS processing read-only. Add separate `tenant-static` capabilities for eligible custom forms. Public reads and manual handoff remain available when a tenant contract is absent. |
| Candidate namespace | Existing mock code intentionally loads `profile(synthetic=True)`. Essential isolation. Genuine profile authoring required JSON. Missing owner configuration. | Static live path uses current real profile namespace and same-namespace PDF registration exclusively. The setup wizard stages and confirms claims and configures policies without editing database records. |
| Browser navigation and form discovery | `browser.mock_session` only serves the fixture origin. Permanent isolation for mocks. Genuine dynamic browser behavior, sessions and tenant authentication were unsupported. | Live preparation reads static HTML through an isolated HTTP client, accepts a reviewed semantic form schema, and never runs JS or opens an authenticated browser. Cross-origin and active forms require a compatible permissioned adapter or manual use. |
| Field mapping and PDFs | The generic resolver and mock upload were designed for the fixture origin. Missing live operation. | Use verified owner facts and contextual reviewed answers locally. Accept one selected role PDF in the static contract after checksum verification. Reject changed, sensitive mandatory and unsupported controls. |
| Autosave, file upload, owner consent | Mock routing could never expose real data. A genuine browser could trigger autosave or background uploads. Essential security and missing live implementation. | No application values are passed to any preflight or preparation request. A résumé and answers are marshaled locally and sent in a single admitted multipart POST. A standing or supervised owner grant covers that entire transfer. |
| Tenant permission and owner approval | `Store.add_grant`, `reserve` and `admit` were mock-only. Permanent synthetic guard plus missing live authorization. | Separate DPAPI-backed registry for documented operator permission, separate live owner grants and exact manifest checks. Do not infer permission from a public ATS API, employer URL or owner consent. |
| Submission admission | Mock fixtures admitted a single request by attempt ID. Genuine POST was absent. Missing implementation. | Live ledger transaction checks current capability, scope, stop, grant, profile revision, résumé identity, role and answer constraints and then persists a unique tombstone before the one POST. |
| Receipt verification | Fixture markers and fixture ledger can verify only mock applications. Essential scope separation. | Live status requires a response from the exact admitted HTTPS operation, with a configured receipt element containing the same job identifier and a valid tenant reference format. Evidence retains a SHA-256 digest and status. Generic responses are unverified. |
| Crash reconciliation | The pre-existing mock ledger can independently reconcile its fixtures. Genuine remote idempotency/receipts were absent. Missing live evidence and external permission. | On restart, a live attempt with no durable outcome becomes ambiguous. Reconciliation reports the tombstone and any stored confirmation without sending another request. Tenant-assisted verification of lost responses is still required. |
| Sessions | Mock owner sessions use encrypted, app-bound storage with expiration and revocation. Genuine credential/session adapter missing. | The supported static contract has no credentials, cookies, or MFA. Expired mock state can be pruned. Use the official browser for legitimate unsupported authentication. |
| AI provider | Typed offline and OpenAI-compatible integration existed, but actual successful inference was unverified. Missing provider configuration. | Add local configuration and metered synthetic probe. The available OpenAI credential returned HTTP 401. No Ollama CLI or local model configuration was discovered. Deterministic mapping remains available. |
| Privacy and retention | PII and evidence minimization existed, with M3 redaction and retention partial. Missing operational controls. | Add pattern redaction, count-only log inspection, configurable live retention, pruning of expired evidence/sessions, and private-data deletion that keeps de-duplication tombstones. |

## Dependency graph

```mermaid
flowchart LR
    Url[Owner URL] --> Read[Validated public resolution and ATS listing]
    Read --> Manual[Manual handoff for unsupported workflow]
    Read --> Cap[Platform or tenant permission record]
    Cap --> Prep[HTTPS static form inspection]
    Owner[Verified owner profile and role PDF] --> Prep
    Prep --> Local[Local prepared manifest]
    Local --> Grant[Distinct owner transfer and submission grant]
    Grant --> Fresh[Current capability, form, facts, revision and emergency stop]
    Cap --> Fresh
    Fresh --> Attempt[Durable one-attempt admission]
    Attempt --> Post[Single pinned HTTPS POST]
    Post --> Verify[Job-bound independent response reference]
    Post --> Ambiguous[Unverified or ambiguous tombstone]
```

For genuine preparation, resolve a specific published posting, obtain tenant permission to inspect the exact static applicant form, register the observed contract, and create an owner profile with verified facts and a role PDF. A genuine POST additionally requires permission for the actual transfer and submission, explicit owner authorization of the reviewed manifest and receipt evidence from the tenant. Successfully staging a document or creating a grant never proves platform permission. Tenant registration records the operator’s attestation and does not independently establish the truth of the external permission.
