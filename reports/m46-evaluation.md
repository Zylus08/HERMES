# HERMES M4.6 operational evidence

December 6, 2026. Implementation commit `24c93dff1f24b2ec057663113199f2d2f7ceff0f`. Baseline implementation `d4869c63004b61dcbd89406aecdb653a8028ffa7` and evidence `abedbd85a7c393b029e7b8213235148f806c8e59` were found on a clean working tree. The baseline was reproduced with 50 passing tests. Prior synthetic benchmark totals were checked against their recorded raw results. No expanded fixture-count benchmark was used as live evidence. [Baseline regression](m46-baseline-output.txt) · [Prior benchmark evidence](m4-evaluation.md)

## Completion classifications

- **OFFLINE VERIFIED.** The isolated mock suite and static transport contract tests cover normal paths, blocked destinations, unauthorized transfers, duplicate and ambiguous outcomes, and interrupted admissions. The setup wizard was also exercised through the installed PowerShell CLI. [Raw regression](m46-regression-output.txt) · [CLI evidence](m46-cli-output.json)
- **LIVE TRANSPORT IMPLEMENTED.** The credentialless HTTPS adapter supports an explicitly reviewed, single-origin static tenant contract. It prepares locally and submits once after matching tenant permission and owner approval. The independently implemented test transport parses the actual multipart body, verifies the résumé bytes and known facts and produces or deliberately withholds a job-bound reference. This is local evidence of the interface, routing policy and state machine. [Live design](../docs/m46-live-architecture.md) · [Contract tests](../tests/test_m46.py)
- **BLOCKED BY EXTERNAL PERMISSION.** A consenting external tenant and its verified form and receipt contract were unavailable. Hosted ATS public listing retrieval was checked independently. All three public lookups returned a title and nonempty description. Greenhouse, Lever and Ashby employer-side write APIs are separate from those public reads. The user or tenant must supply a sandbox or approved static form. Greenhouse documents employer-managed sandbox access and separate sandbox credentials. [Public ATS output](m46-public-ats-output.txt) · [Greenhouse sandbox](https://support.greenhouse.io/hc/en-us/articles/17053185557787-Use-a-sandbox)
- **BLOCKED BY PROVIDER CONFIGURATION.** An official OpenAI endpoint probe used only a synthetic label. The diagnostic returned HTTP 401 and supplied no model output or token usage. A valid provider credential or configured Ollama model is needed for genuine inference. The deterministic provider returned typed output in the CLI exercise. [Initial attempt](m46-provider-probe.json) · [Status diagnostic](m46-provider-diagnostic.json)
- **BLOCKED BY OWNER AUTHORIZATION.** No genuine application was provided and authorized for actual external execution. The owner pilot guide includes exact preflight, capability registration, preparation, review, authorization, execution and evidence commands for a consenting tenant. [Owner operating guide](../docs/m46-owner-guide.md)

## Verification details

| Check | Evidence |
|---|---|
| Baseline and final regression | 50 of 50 passed before implementation. The final 75 of 75 passed in 83.83 seconds through Gravitas, with all 50 original cases preserved. |
| Owner onboarding | One scripted PowerShell session used only fictional PDF data. It saved seven verified facts, one intentionally unverified fact, two registered role PDFs and one reviewed contextual answer. Two role profiles were ready in that disposable local database. |
| Generic URL resolution | The suite independently checks a multi-hop redirect, an employer landing alias, query preservation, a canonical Greenhouse embed alias, a loop, hostile scheme and credential cases, HTTP 410, HTTP 401 and a DNS answer resolving to a private address. |
| Controlled preparation and submission | Pure contract tests exercise resume isolation, GET-only preparation, required grants, stale profile/form content and cross-origin actions, approved multipart submission and job-bound receipt parsing. The transport is injected locally, so no third-party endpoint receives fixture data. |
| Authorization and recovery | Tests cover interrupted pre-admission operations, interruption after admission and before confirmation, a lost response, ambiguous nonreceipt and a POST redirect. The scoped batch can continue when one item requires intervention, and grant cap, revocation and emergency stop prevent new actions. |
| Security debt | Context-scoped screening, credential patterns, redaction checks, encrypted owner settings, expired sessions and evidence, and private-data deletion with retained deduplication tombstones. Browser-extension ingestion remains outstanding. |
| Provider | Offline protocol verified. Official OpenAI diagnostic reached the service and received 401. No successful external inference. |
| Genuine application | The public part was read-only. No live profile upload, form submission or receipt was exercised. |

The final test transcript includes regression names and fault-injection cases. Mypy reported zero issues across 27 source files and Python compilation passed. The M4.6 matrix contains 14 PASS, two PARTIAL and four BLOCKED gates. [Final regression](m46-regression-output.txt) · [Static verification](m46-static-output.txt) · [Machine-readable gates](acceptance.json)

## Reproduction

```powershell
.\.venv\Scripts\python.exe -m pytest -vv --tb=short
.\.venv\Scripts\python.exe -m mypy hermes scripts
.\.venv\Scripts\python.exe -m compileall -q hermes scripts tests
.\.venv\Scripts\python.exe scripts\smoke_live.py
.\.venv\Scripts\hermes.exe live-capability schema
.\.venv\Scripts\hermes.exe provider test
```

Chronium ran with its sandbox enabled. In the managed verification environment, Playwright needed the local process-launch approval path. The genuine provider diagnostic used an explicit network request with a fictional hint and the credential supplied through `OPENAI_API_KEY`. Keep the provider’s actual credential out of source control and diagnostic output.
