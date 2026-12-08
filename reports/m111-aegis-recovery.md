# HERMES M11.1 AEGIS Recovery

**Release decision — RELEASE BLOCKED.** A supervised, fictional-data Windows rehearsal remains supported. Required full intervention and production-dashboard lifecycle verification remains incomplete. The current readiness decision uses the new challenge and runtime measurements alongside those verification gaps. [Cumulative acceptance](acceptance.json) · [M12 checklist](../docs/m12-owner-activation.md)

The starting tree was clean at `246afa74ccb380a725fd4a546f92002bdf17ebf6`, with AEGIS remediation `bd9523e3fc06d75ae53f7038c2a988dcda76c1fa`. Before production edits, all 186 Python and three frontend tests passed, and TypeScript/Vite built the production bundle. The original frozen inputs, annotations, hashes and results remain intact. [Starting Python transcript](m111-baseline-python.txt) · [Starting frontend transcript](m111-baseline-frontend.txt) · [Starting production build](m111-baseline-build.txt) · [Original corpus freeze](m11-corpus-freeze.json)

## Findings and recertification

1. **Original six link misassociations.** Cases 24 and 103 split the company label into a new section when it followed the role. Case 28 collapsed two unlabeled employer–role headings into one section. Case 33 did the same for inline parenthesized links, case 38 for role arrows under a shared employer, and case 128 for Hinglish role-link pairs. AXON now records structural ranges, labeled destination types, evidence spans, requisition identity and whether association is unresolved. The reviewed association binds source, exact destination and resolved requisition into browser manifest validation. [Per-case failure register](m111-historical-failures.json) · [Binding](../hermes/axon.py) · [Admission](../hermes/applicant_ledger.py)

2. **Original three false eligibility decisions.** Case 18 missed the hard six-month commitment while accepting the required graduation year. Case 20 treated an exact calendar commitment as a duration minimum. Case 94 missed the mandatory doctorate and accepted based on onsite work alone. Typed constraints distinguish verified exact commitments from capacity and preserve uncertainty for unmodeled terms. [Original and corrected decisions](m111-historical-failures.json)

3. **Other eligibility failures.** Thirteen historical mismatches were conservative misses involving graduation language and bounds, verb-form mandatory cues, duration, sponsorship, degree, skills and work mode. An evaluation of the corrected code also found that the original conjunction matcher omitted the language name Go. Recovery adds exact alias and hard-constraint checks. Unsupported compositions and conditional exceptions still require review. [Historical candidate cases](m111-historical-failures.json) · [Development cases](../tests/test_m111_reasoning.py)

4. **Screening failure.** The shared field classifier treated the training noun *certification* like a legal certification declaration. It now permits a previously approved exact training question while retaining protected wording for attestations, consent and sensitive declarations. The original input and annotation were preserved. [Screening entry in the register](m111-historical-failures.json) · [Certification regression](../tests/test_m111_reasoning.py)

5. **Corrected historical results.** On 182 inspected cases, link precision and recall each reached **98.91%**, employer precision **97.66%**, routing **179/182 (98.35%)**, and role/link misassociations **0**. One URL differed from gold by its source query parameter. Eligibility reached **100/100** with zero false positives, and screening reached **300/300**. Historical inputs were used for diagnosis and regression. [Historical results](m111-historical-metrics.json) · [Per-case outputs](m111-historical-raw.json)

6. **Frozen independent results.** The new AXON set contained **208** cases. Link precision was **98.62%**, link recall **99.31%**, employer precision **98.95%**, and routing **204/208 (98.08%)**. One incorrect role/link pair appeared in a proposal requiring review. Zero automatic associations were wrong, and zero destinations or recruiter addresses were invented. The first candidate set scored **196/208 (94.23%)** with **two false eligibility outcomes**. A separately frozen candidate confirmation after development fixes scored **203/208 (97.60%)**, with **zero false eligibility**, zero false ineligibility and zero unsupported references. All 312 screening decisions matched, with zero invalid reuse or sensitive automatic answers. A single author wrote the new annotations. [Challenge freeze](m111-challenge-freeze.json) · [First challenge](m111-challenge-metrics.json) · [Confirmation freeze](m111-candidate-confirmation-freeze.json) · [Confirmation metrics](m111-candidate-confirmation-metrics.json)

7. **Automatic coverage.** AXON resolved **142/208 (68.27%)** cases without review flags and correctly accepted links for **75.69%** of annotated links at **100%** selective accuracy. Candidate confirmation decided **104/208 (50.0%)** outcomes automatically, and all 104 agreed with their labels. These are evaluation routing decisions. Real transfers still require separate authority. [AXON coverage](m111-challenge-metrics.json) · [Candidate coverage](m111-candidate-confirmation-metrics.json)

8. **Owner review burden.** AXON flagged **66/208 (31.73%)** cases for review. Candidate confirmation left **104/208** unknown, including five conservative abstentions on eligible cases. These separate datasets do not establish the rate at which both reviews would affect the same opportunity. [Challenge outputs](m111-challenge-raw.json) · [Confirmation outcomes](m111-candidate-confirmation-raw.json)

9. **Original 89.63 s p95.** The application list ran a full detail read per application before filtering/paging. Profiling the original implementation at 100 rows observed **205 SQLite connections and 100 detail reads** for one request. Search scanned and decrypted plan, review and source records prior to paging. The original 1,600-record latency also included overlapping system activity. The old transcript cannot partition exact contention or browser scheduling costs. [Historical benchmark](m11-benchmark.json) · [Diagnostic profile](m111-diagnostic-profile.json)

10. **Corrected isolated and concurrent latency.** At 1,600 records, isolated application-list p95 was 159 ms and search p95 was 428 ms. Concurrent application-list p95 ranged from 199 ms to 307 ms. Concurrent search p95 ranged from 490 ms to 813 ms. The table below records all five isolated sizes and the concurrent measurements. [Isolated profile and distributions](m111-performance-isolated.json)

11. **Equivalent workload gain.** The original-code application p95 at 1,600 records was 60.21 s isolated. The corrected run measured 159 ms, a 99.74% reduction. The original retest had 5 requests and the corrected run had 100. The earlier 89.63-second p95 was a separate overlapping run and remains independently recorded. [Original-code snapshot](m111-performance-before.json) · [Corrected snapshot](m111-performance-isolated.json)

12. **Overlapping timeout.** An early recovery browser run reached its **inspect** polling deadline during bulk ledger preparation. This was a different action from the original submit timeout. The original submit polling timeout did not recur in the measured final controlled workflow. The report preserves both observations and separates polling failure from remote outcome. [Timeout assessment](m111-contention.md)

13. **Interventions.** The matrix inventories the 13 required categories and additional blocked, retryable and unverified states. Full per-category verification across resolution, restart and stale state remains incomplete. [Lifecycle matrix](m111-workflow-matrices.md)

14. **Critical dashboard workflows.** The production bundle exercises representative exact authorization, intake, résumé registration, application handoffs, and uncertain mail reconciliation. The matrix records remaining full browser lifecycle and accessibility gaps. [Production workflow matrix](m111-workflow-matrices.md) · [Browser screenshots](m111-browser/)

15. **OCR crash cleanup.** The new pipeline eliminates the HERMES scratch PNG. Windows PowerShell passes stdin into an in-memory random-access stream for the same Windows OCR engine. A fixture interrupts the child after part of the fictional raster enters the pipe and asserts the controlled temp directory stays empty. Recovery restarts the store and extracts the fictional canary through actual Windows OCR. Pre-existing scratch files and OS paging/crash dumps remain outside this verification. [Windows OCR test](../tests/test_m111_privacy.py) · [Stream API](https://learn.microsoft.com/en-us/dotnet/api/system.io.windowsruntimestreamextensions.asrandomaccessstream)

16. **Regression identities.** All 186 baseline identities survived. The final Python counts were 218 passed. Three frontend tests and the production build also passed. [Identity comparison](m111-regression-identities.json) · [Final transcript](m111-final-regression.txt)

    The first integrated run preserved all 186 baseline cases and found two errors in newly added browser fixtures. The message assertion matched both its visible subject and a JSON evidence block. The email fixture used a role without a matching résumé and reused an already registered address. I corrected the selector and fictional inputs, then verified both workflows before rerunning the suite. [First integrated run](m111-first-integrated.txt) · [Targeted rerun](m111-workflow-rerun.txt)

17. **New soak.** The run completed 1801.172 seconds over 891 cycles with 0 unrecovered failures. Peak process-tree RSS was 94.85 MiB. Final database size was 6,791,168 bytes, with SQLite integrity ok. The planned midpoint service restart took 0.266 seconds. [Soak samples](m111-soak.json)

18. **Open findings.** The workload deadline observation, incomplete lifecycle coverage, native advisories and residual same-owner privacy scope remain documented. AEGIS-05 mail uncertainty and AEGIS-08 scratch persistence have targeted recovery evidence. Independent AXON/candidate targets now support closing AEGIS-07 for the measured cases. [Finding-by-finding dispositions](m111-aegis-findings.md)

19. **Gates.** The matrix preserves all **210** prior IDs and records M11.1 coverage, historical failures and remaining prerequisites. The unresolved category and critical dashboard gates keep release blocked. Genuine integration gates retain their previous restrictions. [Cumulative acceptance](acceptance.json) · [External register](m11-external-dependencies.md)

20. **Real owner onboarding.** Keep use to supervised fictional-data rehearsal until the remaining mandatory local verification passes. No real candidate data, genuine OAuth, employer action or external send was used during recovery. [M12 checklist](../docs/m12-owner-activation.md)

21. **Release classification.** **RELEASE BLOCKED.** Production onboarding requires the remaining local workflow and operational proof. Recovery did not proceed to M12. [Release gate](acceptance.json)

## Scope and evidence

- [Frozen original results](m11-evaluation-metrics.json), [historical root-cause register](m111-historical-failures.json), [development AXON cases](../tests/test_m111_axon.py), [development eligibility and screening cases](../tests/test_m111_reasoning.py), [first independent challenge](m111-challenge-raw.json), and [second candidate challenge](m111-candidate-confirmation-raw.json).
- The owner backup and restore test exercises SQLite WAL snapshotting under the same Windows identity. It checks versioned profile data, applicant events, persisted grant expiry, ambiguous interruption, and the attempt tombstone. Admission remains blocked after restore. [Backup and restore assertions](../tests/test_m111_privacy.py) · [Final transcript](m111-final-regression.txt)
- Repeated controlled admission checks assert one ATS request, one Gmail send, no repeat handler execution after lock retries, and explicit reconciliation after simulated storage failure. The soak exercises intake and list projections. Single-application recruitment history is covered separately by Chromium batch review and its exact-lookup regression. [Repeated admission and persistence](m111-repeat-admission-after-scope.txt) · [Browser timings](m111-browser-performance.json)
- Corrected interactive results include cold runs, warm-up and 100 measured requests per endpoint at each required isolated size. Concurrent modes specify their actual work. Measurements use fictional ASGI endpoints with production auth and SQLite on the Windows target. See profiles for wire bytes, selected rows, query counts and plans. The profile captures wall and CPU time, connection/query counts, returned rows and wire size. SQLite execution time includes any lock waits. Exact Windows scheduler and SQLite lock wait components were not separately captured. Application list data remains encrypted at rest. The warm bounded cache stores compact process-local projections under a ciphertext digest, and application state and authorization remain live ledger reads. Actual Chromium measurements on the same fictional record distributions are recorded separately. The corrected dashboard cold overview took 7.90 s at 1,600 records and 26.36 s at 5,000 records. Production pagination p95 was 269 ms at 1,600 records and 452 ms at 5,000 records. Guarded batch review appeared in 222 ms at 1,600 records and 393 ms at 5,000 records. The batch submit control remained disabled without approval. [Production browser timings](m111-browser-performance.json).
- The product exposes protected per-record résumé and source downloads and an ICS calendar export. A full-ledger export route is absent. The interactive distributions do not count file downloads or the overview's unpaginated aggregation as paginated list requests.
- The feature freeze remained in effect. The release evidence commit follows separate AXON, candidate, performance and workflow/privacy commits on the existing local branch.

## Measurement protocol

The test machine was Windows 11 build 26300 on an Intel Core i7-12650H with 16 logical processors and 16,831,729,664 bytes of physical RAM. Seed workloads use five kinds of fictional source and an injected deterministic read resolver. The original and corrected API requests use clones of the same SQLite snapshots. The concurrent modes add work through the task queue, controlled employer-feed refresh, or independent Chromium and Gmail service contracts. Each mode ran separately. The prior overlapping M11 measurement remains independently recorded.

From the repository root, use the existing Windows Python environment and an empty disposable benchmark directory. Run the isolated probe without an unrelated test suite or background benchmark. Change the scenario separately to reproduce each concurrent mode.

~~~powershell
$env:PYTHONPATH = "$PWD;$PWD\tests"
.\.venv\Scripts\python.exe scripts/m111_profile.py seed --directory .hermes\recovery-bench
.\.venv\Scripts\python.exe scripts/m111_profile.py probe --directory .hermes\recovery-bench --samples 100 --profile --output .hermes\recovery-isolated.json
.\.venv\Scripts\python.exe scripts/m111_browser_profile.py --directory .hermes\recovery-bench --output .hermes\recovery-chromium.json
.\.venv\Scripts\python.exe scripts/m111_soak.py --seconds 1800 --output .hermes\recovery-soak.json
~~~

## Measured latency

| Records or workload | Application p95 | Search p95 | Scope |
|---|---:|---:|---|
| 100 | 61 ms | 129 ms | Isolated. 100 measured requests per endpoint. |
| 500 | 87 ms | 176 ms | Isolated. 100 measured requests per endpoint. |
| 1,000 | 127 ms | 331 ms | Isolated. 100 measured requests per endpoint. |
| 1,600 | 159 ms | 428 ms | Isolated. 100 measured requests per endpoint. |
| 5,000 | 487 ms | 1,651 ms | Isolated. 100 measured requests per endpoint. |
| background tasks | 291 ms | 704 ms | Approx. 1,600 records. stage 168 / commit 42. |
| discovery | 199 ms | 490 ms | Approx. 1,600 records. controlled-discovery-refresh 344. |
| browser communication | 307 ms | 813 ms | Approx. 1,600 records. controlled-gmail-profile 1 / controlled-browser-preparation 1. |
| background tasks | 641 ms | 1,535 ms | Approx. 5,000 records. |
| discovery | 681 ms | 1,874 ms | Approx. 5,000 records. |
| browser communication | 770 ms | 1,870 ms | Approx. 5,000 records. |
