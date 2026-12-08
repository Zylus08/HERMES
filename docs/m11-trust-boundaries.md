# AEGIS architecture and threat model

HERMES is a single-owner Windows application. The PowerShell launcher starts FastAPI on literal IPv4 loopback. FastAPI serves the bundled React application and task API. Chrome/Edge can run the unpacked MV3 capture extension separately from the guarded Chromium browser operator. All audit traffic that exercised writes went to independently implemented fictional services.

M11.1 Recovery replaced the OCR scratch path described in the historical assessment with a pipe to a Windows in-memory random-access stream. AXON now seals the reviewed source association into the application checklist and validates its digest before guarded browser actions. [Recovery assessment](../reports/m111-aegis-recovery.md)

```mermaid
flowchart LR
  User[Windows owner] --> Launcher[PowerShell launcher]
  Launcher --> API[Loopback FastAPI and static bundle]
  User --> UI[Dashboard session and CSRF]
  UI --> API
  Page[Untrusted pages, email, files and OCR] --> Stage[AXON typed proposals]
  Capture[Explicit extension capture] -->|Exact origin and capture token| Stage
  Stage --> API
  API --> Store[(SQLite, WAL and DPAPI protected records)]
  API --> Task[Durable task queue]
  Task --> Review[Candidate evidence and scoped approvals]
  Review --> Attempt[Application and communication admission ledgers]
  Attempt --> Browser[Guarded browser and tenant permission]
  Attempt --> Mail[Fixed Gmail API and OAuth scopes]
  Task --> Reads[Bounded public HTTPS reads]
  Task --> Model[Optional provider with field-label consent]
  Browser --> Receipts[Independent confirmation or reconciliation]
  Mail --> Receipts
  Receipts --> Store
  Store --> Backup[Owner-controlled coherent SQLite backup]
```

| Boundary | Assets and enforcement | Implementation |
|---|---|---|
| Owner to loopback | Literal Host, exact Origin and Fetch Metadata, one-use bootstrap, expiring session cookie and separately bound CSRF token. Authenticated owners can access their own profiles, exports and protected evidence. | [API](../hermes/nexus.py) · [Launcher](../start-hermes.ps1) |
| Tab to capture | The user invokes the extension UI for the active tab. The capture token is independent of dashboard credentials. Browser capture stages selected visible data only. | [Manifest](../extension/manifest.json) · [Extension sources](../extension/) · [Production API](../hermes/nexus.py) |
| Untrusted source to decision | Intake, PDF, OCR, email and discovery return evidence and review proposals. Provider requests are optional and field-label disclosure is consented. Provider hints can inform field mapping. Claims, answer values and permissions come from trusted local state and owner decisions. | [Parsing](../hermes/axon_inputs.py) · [Opportunity intake](../hermes/axon.py) · [Model connectors](../hermes/provider.py) · [Screening](../hermes/screening.py) |
| Candidate material to persistence | Store verifies sources, revisions, document hashes and scoped screening memory. DPAPI seals candidate identity, résumés, supporting evidence, application/browser checkpoints, Gmail credential records, task inputs and private outputs. Operational IDs, states and timestamps may remain clear. Backups inherit original ciphertext and also contain clear operational metadata. | [Store](../hermes/store.py) · [Candidate intelligence](../hermes/knowledge.py) · [Communication](../hermes/liaison.py) · [Task engine](../hermes/nexus_tasks.py) |
| Credential to destination | Gmail uses a verified account, Desktop OAuth state and PKCE with fixed Google routes. X app credentials and model keys come from the launcher environment. Standard model keys are bound to official hosts. Explicit custom keys are scoped by configured hostname. | [Gmail](../hermes/gmail.py) · [Provider configuration](../hermes/provider_setup.py) · [Social intake](../hermes/axon.py) |
| Approval to external write | Browser and static application paths and Gmail send use distinct grants and admissions. The browser restricts routes and transport behavior and checks the destination, job, verified facts, document hashes and manifest digest. Mail checks account, recipient, content, attachments, association, scopes and immutable draft identity. | [Browser workflow](../hermes/applicant_browser.py) · [Browser ledger](../hermes/applicant_ledger.py) · [Static transport](../hermes/live.py) · [Mail ledger](../hermes/liaison.py) |
| Outcome to receipt | A durable admission persists before external I/O. Verified outcomes require job- or message-specific confirmation. When evidence is absent or conflicting, uncertainty remains visible and the attempt cannot be blindly replayed. Emergency stop applies before admission. An already admitted request may complete. | [Browser ledger](../hermes/applicant_ledger.py) · [Mail ledger](../hermes/liaison.py) · [Intervention inbox](../hermes/nexus_views.py) |

## STRIDE assessment

Likelihood is conditional on the stated preconditions. Severity reflects impact if the control fails. Evidence comes from defensive assertions through normal entry points and source review. See the [results](../reports/m11-aegis-evaluation.md) and [scope of fixtures](../reports/m11-aegis-findings.md).

| STRIDE | Threat and assets | Severity / likelihood | Preconditions | Control and verification | Residual |
|---|---|---|---|---|---|
| Spoofing | Non-owner browser context claims a dashboard session or capture identity | High / Possible | Local listener and an unauthenticated client or foreign origin | Check production authentication, bootstrap use, session expiry/logout, exact Origin/Host and capture-scope assertions with defensive API and Chromium tests | A process under the same Windows user can access data and state available to that user. |
| Spoofing | Fake employer, recruiter or official-looking destination | High / Likely | Ambiguous or misleading opportunity evidence | Preserve evidence, require review, consent against exact destination and verified recipient | Six role-to-link associations were incorrect in the novel corpus. Verify routes manually for rehearsals. |
| Tampering | Altered candidate fact, document, application, answer or email after review | High / Possible | Existing manifest or draft changed before admission | Immutable hashes, profile revisions and authority checks at admission. Historical and current controlled drift tests | The full factorial combination of changes and intervention paths remains incomplete. |
| Tampering | Untrusted job, page, provider or PDF proposes a sensitive answer or action | High / Likely | Malicious or mistaken source/provider output | Source data and typed hints carry no approval. Guarded route and receipt checks, controlled attachments, OCR and model tests | Provider output diversity and live rendering variation remain unmeasured. |
| Repudiation | Ambiguous network outcome presented as confirmed or replayed | High / Possible | Response lost after admission or interrupted persistence | Independent ATS/Gmail fixtures count actual writes. Ledger tests assert reconciliation, positive confirmation and restart markers | Genuine ATS and Gmail reconciliation still requires authorized external evidence. |
| Information disclosure | Candidate document, token, a rendered response or backup leaks | High / Possible | Malicious destination, local data recovery, recorded logs or compromised user | Protected fields with same-user DPAPI, server-side download and cache checks, in-memory document/draft staging and canary backup tests | OCR subprocess can leave its normalized temporary file after abrupt shutdown. Explicit exports and old backups are owner-managed. Cross-account restore and forensic recovery were outside the verified scope. |
| Information disclosure | Provider connection crosses the configured credential boundary | High / Possible | Misconfigured endpoint, environment or DNS | Exact host policy, known-key binding, direct DNS-validated pinned HTTPS, no redirects and numeric loopback for local Ollama. Controlled transport and endpoint rejection | HTTPS authenticates the remote endpoint. The approved provider can retain content sent under owner consent. |
| Denial of service | Locked or full disk, task queue race, oversized sources or slow dependency | Medium / Likely | Local contention, unavailable storage or heavy inputs | SQLite WAL, bounded lock retries, retry of persistence only, structured task state, body and raster limits. Repeated busy tests, simulated full disk and Windows restart tests | Worker health exposes interruption. Recovery from an unavailable disk requires storage restoration and restart. Load thresholds remain workload-specific. |
| Elevation of privilege | Untrusted document decoder, browser or extension turns data into local code execution | High / Possible | A vulnerable runtime handles an untrusted input | Python dependency scan, explicit raster decoder selection, sandboxed Chromium and minimal extension permissions evaluated | OS, browser, OCR runtime and document parser require continuing patching. Arbitrary file formats and uncontrolled extension code are outside this certification. |
| Elevation of privilege | Approved operation escapes platform or owner scope | High / Possible | An application or mail grant exists | Separate tenant permission/owner approval, current revision, exact route, scope, expiry and stop checks. Controlled write counts and intentional refusal cases | Destination policy beyond the tested permissions and platforms requires independent review. |

DPAPI protects sealed material at rest under the corresponding Windows identity. Software operating as that user can request decryption. A compromised operating system undermines the trust boundary. DPAPI provides no guarantee of forensic erasure, protection of exported plaintext, or portability to a different account. The packaging evidence covers restoration under the same user. [Windows CryptProtectData](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata) · [SQLite backup API](https://www.sqlite.org/backup.html)
