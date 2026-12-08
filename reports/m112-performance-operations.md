# Cold Mission Control, interactive performance, and recovery

## Cold browser timing

The same Chromium build and timing harness visited loopback, completed the one-use bootstrap, and measured visible navigation and the enabled **New intake** button as the first usable event. The complete event required **Application queue** and the exact unique count. Each ledger snapshot was copied into a disposable database for its run. The starting archive used the original committed application and frontend bundle. [Before browser trace](m112-browser-before.json) · [After browser trace](m112-browser-after-isolated.json) · [Historical browser run](m111-browser-performance.json)

| Fictional opportunities | Usable before | Usable after | Complete before | Complete after | Proposed after budgets |
|---:|---:|---:|---:|---:|---|
| 1,600 | 0.271 s | 0.237 s | 7.841 s | 3.182 s | 2 s usable and 5 s complete, both met |
| 5,000 | 0.241 s | 0.204 s | 25.348 s | 12.448 s | 3 s usable met. 10 s complete missed by 2.448 s |

These are paired single cold observations per size. A separate overlapping run recorded 10.348 s complete at 1,600 and 10.935 s at 5,000. Cold time is sensitive to host load. Startup now requests settings once per load, down from two. The navigation shell and a loading announcement are available before confirmed figures appear. [Overlapping browser trace](m112-browser-after.json)

The final committed bundle on the security-serviced CPython 3.14.10 release runtime recorded 0.264 s usable and 4.200 s complete at 1,600 records, and 0.284 s usable and 11.979 s complete at 5,000. This repeated timing preserves the same browser events and exact counts. The earlier archive pairing used the original development interpreter on both revisions. [Final runtime browser trace](m112-runtime314-browser.json)

## Measured cold call paths

| Path | Original profile | Final profile | Interpretation |
|---|---|---|---|
| Overview, 1,600 | 14,400 unseal calls, 3,200 full details, 17.648 s wall | 6,400 unseal calls, zero full opportunity detail objects, 2.260 s wall | The original metrics and deadlines each loaded the full unpaginated opportunity detail list, then reread source kinds for counts. |
| Overview, 5,000 | 45,000 unseal calls, 10,000 full details, 59.851 s wall | 20,000 unseal calls, zero full opportunity detail objects, 12.433 s wall | Sources, interventions, deadlines and count aggregations share protected summary cards. |
| First search, 1,600 | 4,850 unseal calls, 7.611 s profiled | 4,850 unseal calls, 2.918 s profiled | Cold exact substring search still constructs the protected search projection. Call count stayed the same for this workload, so elapsed differences include host conditions. |
| First search, 5,000 | 15,050 unseal calls, 9.447 s profiled | 15,050 unseal calls, 9.191 s profiled | Cold search remains materially slower than warmed pagination. |

Statistical profiling, SQL tracing and separate host loads make these wall times diagnostic observations. At 1,600, the original overview made five profile reads totalling about 32 ms in the endpoint profile. The fixture was offline, so connected-mail and follow-up work did not explain the dominant cold result. In the connected path the overview now shares mailbox projections with interventions and omits follow-up recommendations, which remain available from Communications. Browser receipt dates use the existing admission timestamp values. The ledgers still use the same protected source and checklist records and exact totals. [Before call profile](m112-cold-before.json) · [After call profile](m112-cold-after.json)

## Established paginated reads

One hundred authenticated requests per endpoint, size, and scenario. Timings are p95 milliseconds after the reported warm-up. The browser communication workload adds a separate controlled application, and the trace reports the resulting 1,601 or 5,001 application matches. Search returns the unchanged benchmark opportunity total. Each response keeps the same page semantics. [Isolated](m112-performance-isolated.json) · [Background tasks](m112-performance-background-tasks.json) · [Discovery](m112-performance-discovery.json) · [Browser and mail overlap](m112-performance-browser-communication.json)

| Scenario | 1,600 applications | 1,600 search | 5,000 applications | 5,000 search |
|---|---:|---:|---:|---:|
| Isolated | 102.06 | 273.60 | 249.96 | 729.74 |
| Background tasks | 141.44 | 305.05 | 302.39 | 774.18 |
| Discovery | 115.45 | 298.07 | 234.98 | 676.00 |
| Browser plus controlled mail reads | 104.27 | 262.45 | 279.13 | 824.72 |

The established 1,600-record limits of 1,000 ms isolated list, 2,000 ms concurrent list, and 2,000 ms concurrent search passed. At 5,000 records, the warm worst-case application and search p95 improved relative to M11.1's 770 ms and 1,874 ms. The browser's ten-click pagination sample reached 786 ms p95 at 5,000 versus 463 ms on the paired archived run, indicating greater tail variation at the rendering layer. The bounded search/card caches hold up to 8,192 entries each. The traces report exact result counts and process-tree memory including native Chromium where present. [M11.1 benchmark](m111-performance-comparison.json)

The final-runtime repeat kept the same page semantics and ran while the soak was active in a separate process. The term isolated in its trace refers to zero auxiliary load in the benchmark process. At 1,600 records, CPython 3.14 recorded 92 ms isolated and 224 ms concurrent application p95, and 272 ms isolated and 556 ms concurrent search p95. At 5,000 records, p95 was 592 ms for isolated application lists and 1,854 ms for search, and 538 ms for concurrent lists and 1,364 ms for concurrent search. These API measurements show higher tails than the main four-scenario run. The runtime, dependency versions and host workload differ, and no single cause was established. The 5,000-record production Chromium pagination sample on this runtime was 314 ms p95. [Release runtime isolated](m112-runtime314-isolated.json) · [Release runtime overlap](m112-runtime314-browser-communication.json) · [Release runtime Chromium](m112-runtime314-browser.json)

## Timeout and recovery

The starting M11.1 historical application-submit polling timeout still has no conclusive root cause. M11.2 deliberately paused a controlled application after its ATS service recorded one request and before receipt handling completed. A 200 ms browser observation timed out while the durable task was **running**. This status proved neither failed delivery nor verified receipt. After controlled interruption and restart, the same application needed reconciliation and no second write occurred. [Historical contention](m111-contention.md) · [Controlled timeout transcript](m112-focused-browser.txt) · [Browser checkpoint](m112-browser/nexus-m112-interrupted-admission.png)

The authenticated `GET /api/task/{id}` detail contains the durable task ID, state and progress. Its `diagnostics` field adds the operation and UTC start times, elapsed and queue time, database span totals, current database spans, browser checkpoint class, committed external admission, and confirmation or reconciliation evidence state. Durations are monotonic. The snapshot is retained for the most recent 100 tasks in the running process. After restart the state and original attempt come from SQLite and the dedicated application or mail ledger. Counters and fixed labels exclude request contents, credentials, session tokens, candidate facts, document contents, email bodies and screening answers. Capture only the diagnostic field and task identifiers for troubleshooting. [Timing implementation](../hermes/task_diagnostics.py) · [Durable task state](../hermes/nexus_tasks.py)

Three fresh processes independently ran concurrent ATS and Gmail admission checks, three SQLite contention positions and a storage-failure case. The independent counters admitted at most one approved request in each case and the integrated browser refused stale and revoked requests. [Three-process transcript](m112-repeat-admission.txt) · [Recovery and receipt lifecycle](m112-intervention-lifecycle.md)

The first M11.2 soak was stopped after the temporary database disappeared from the system temp location. Its surviving progress file records 176 errors by 300.6 seconds. The cause of the disappearance was unconfirmed. The repeat used a disposable directory beneath the persistent workspace and pinned source hashes at startup. It ran for 1,800.61 seconds and completed 898 cycles, one planned restart, zero failures and a clean SQLite integrity check. M11.1's 891-cycle soak remains historical evidence. [Aborted soak sample](m112-soak-aborted-progress.json) · [Final soak](m112-soak-final.json) · [M11.1 soak](m111-soak.json)
