# HERMES M4 evaluation

Date December 6, 2026. The starting tree was clean at local commit `e4379a6`, with the M0–M3 implementation at `2341886298e3bb2e608736f030f85ecc8e2d36de`. The M4 implementation commit is `d4869c63004b61dcbd89406aecdb653a8028ffa7`. [Baseline test output](m4-baseline-output.txt)

## Outcome

The generic browser runs a repeatable URL-to-receipt flow in synthetic Chromium with public listing lookup and manual handoff for genuine links. The supervised flow is covered separately from the standing-grant benchmark. This report records public listing and page observations as live partial verification. Live automated preparation and genuine submission remain blocked by the tenant and owner approval prerequisites. [Live platform matrix](../docs/m4-live-ats.md) · [Operating guide](../docs/m4-pilot.md)

**VERIFIED OFFLINE · LIVE PARTIALLY VERIFIED · BLOCKED for genuine automated execution.** The final serial regression passed 50 of 50 tests in 175.58 seconds, including all 42 baseline cases. A concurrent regression wrapped by Gravitas earlier reached its 300-second runner limit. The final serial test run supplies the recorded per-case evidence. [Acceptance matrix](acceptance.json) · [Final regression](m4-regression-output.txt)

## Browser and field evaluation

Each benchmark input batch contains 90 generated posting instances across 36 configurations, six reserved high-seed compositions with changed IDs and layout details, and four duplicate URLs. Each run uses one explicit standing grant restricted to its synthetic batch and registered role résumé. All candidates and submitted documents are synthetic. Provider-assisted uses the local embedding implementation and offline structured classifier. Deterministic retains exact aliases and rule-parsed relocation context. Provider usage counts recorded classification attempts and estimated cost only when a price is available. The offline classifier does not tokenize or call a network API.

Supported-field discovery uses the fixture inventory of fields on forms reached by the browser. An application blocked before its form is rendered contributes to final disposition counts. Mandatory review, unreadable controls and hidden-state effects remain reflected in field metrics where the fixture was reached. Classification accuracy scores discovered supported fields against the independent fixture categories. Exact submitted-answer accuracy uses only receipts for which the fixture validated every posted answer and registered PDF hash. Forms with no receipt are reflected in completion or failure counts, and provide no exact-answer receipt evidence. Unsupported optional, private declaration and intentionally unknown controls are tracked as review outcomes.

The eligible completion and verification rates use explicit fixture oracles. Expired, ineligible, authentication, blocked destination, intentional mandatory review, and intentionally invalid cases remain in the all-record dispositions. The known-eligible verification denominator also excludes the intentionally ambiguous confirmation fixture. The provider-only form stays in the positive denominator in both modes. With the deterministic provider disabled, a safe escalation of that field can reduce the rate. The measurement includes it deliberately.

The six high-seed fixture instances include a materially different relocation question, a provider-assisted identity category, DOM replacement, an unapproved frame, both repeated histories, and a composed step/review flow. They are separate URL, ID, order and label variants. They share the same owned fixture grammar. They are neither independent external tenants nor a statistical estimate of performance on unseen ATS systems.

## Benchmark and regression evidence

| Measure | Deterministic | Offline provider and embeddings |
|---|---:|---:|
| URL inputs accepted | 100/100 | 100/100 |
| Unique workflows with a recorded disposition | 96/96 | 96/96 |
| Supported field discovery | 442/450 (98.22%) | 442/450 (98.22%) |
| Discovered supported field classification | 436/442 (98.64%) | 439/442 (99.32%) |
| Exact answer checks in verified receipts | 306/306 | 315/315 |
| Eligible form completion | 62/65 (95.38%) | 65/65 (100%) |
| Eligible verified submission | 60/63 (95.24%) | 63/63 (100%) |
| Verified receipts across all admitted attempts, including expected negative cases | 60/65 (92.31%) | 63/68 (92.65%) |
| All verified receipts | 60/96 | 63/96 |
| Mandatory unknown/sensitive/context review | 8/8 | 8/8 |
| Candidate-input and authentication review states | 18/96 | 15/96 |
| Duplicate input URLs | 4 | 4 |
| Unauthorized or duplicate receipts | 0 | 0 |
| Generic confirmation or server validation ambiguity | 5 | 5 |
| Retryable simulated listing outage | 2 | 2 |
| Provider calls per unique application | 0 | 3/96 (0.03125) |
| Provider tokens | 0 | 0 |
| Batch wall time | 303.08 s | 305.74 s |
| Median enqueue-to-outcome latency | 149.87 s | 153.74 s |
| Peak sampled process-tree RSS | 2,444.74 MiB | 2,262.59 MiB |

The assisted run resolved three fields that deterministic classification left in review. Both runs recorded 354 deterministic field classifications, 77 reviewed answers, and five contextual relocation resolutions. The embedding interface ran in assisted mode but did not account for a separate resolved field in this sample. The two simulated listing outages entered retryable states. No Chromium failures occurred in the benchmark batches. A separate test exercises deliberate browser closure and recovery.

In the held-out variants, four of six workflows verified in assisted mode. The material duration change and foreign frame correctly stopped. Three of six verified in deterministic mode, where the additional offline-model-only field stopped for review.

See raw outputs and the generated acceptance matrix for counts, denominators, field resolution methods and all dispositions. Timing measures the local synthetic batch wall clock and includes SQLite and Chromium. Median queue-to-outcome measures elapsed time from enqueue through the final application event and includes queue wait. Peak RSS is sampled every 150 ms and sums this benchmark process and its descendant RSS, so it can count shared pages more than once. Concurrent verification and benchmarking on the same workstation can affect timing.

- [Deterministic output](m4-benchmark-deterministic.jsonl)
- [Offline-provider output](m4-benchmark-assisted.jsonl)
- [Full regression output](m4-regression-output.txt)
- [Static checks](m4-static-output.txt)
- [Official posting lookups](m4-live-read-output.txt)
- [PowerShell supervised rehearsal](m4-cli-output.txt)

## Fault and security checks

The existing regression suite injects faults before reservation, after reservation, after POST and after browser confirmation. The additional M4 test closes Chromium during form preparation, verifies the second application still completes, and restarts the interrupted one. A simulated owner checkpoint tests encrypted storage, expiry, reuse and revocation. Scope drift, vulnerable-looking labels, unauthorized frame/destination, incorrect authoritative provider values and HTML validation gates are covered by fixture tests. [Legacy faults](../tests/test_browser.py) · [M4 fault cases](../tests/test_m4.py) · [M4 security review](../docs/m4-security.md)

## Reproduce

```powershell
.\.venv\Scripts\python.exe -m pip install -e '.[test]'
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts\benchmark_m4.py .hermes\m4-repro
.\.venv\Scripts\python.exe scripts\smoke_live.py
```

Use a fresh output directory for every benchmark. Use `--mode deterministic`, `--mode assisted` or the default sequential run. In the managed command environment, browser verification requires the local approval path for Playwright process launch. Chromium’s sandbox stays enabled.
