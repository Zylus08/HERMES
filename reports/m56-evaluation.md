# HERMES M5–M6 verification

Run date 2026-12-07. M4.7 implementation baseline `3ab6a74574a32416dffc466c795aba9caf92e669` and its evidence commit preceded this work. M5 implementation `e80e4aaf08fd65b79154f0ab91c9180b80373a42`. M6 implementation `e389dbe0574f1aaf56a63a6e5e9026344a7e0fe5`.

## Regression and acceptance

| Check | Observed result |
|---|---:|
| M4.7 baseline reproduced before implementation | 86/86 |
| M5 regression after fixes | 104/104 |
| M6 final full regression | 115/115 |
| M4.7 test identities preserved in the M5 and M6 runs | 86/86 |
| M5 test identities preserved in the M6 run | 104/104 |
| Mypy | 39 source files passed |
| Acceptance matrix | 31 PASS, 2 BLOCKED across M5 and M6 |

An initial M5 regression exposed that a previously valid telephone value was being reformatted on an unconstrained input. The final code preserves the verified presentation unless the form explicitly requests international compact formatting. The initial M6 trial also surfaced two false location requirements in work-authorization text. The final extractor distinguishes the jurisdiction of the authorization from a work-location requirement. Both fixes were re-evaluated with the full suite. [Baseline output](m56-baseline-output.txt) · [M5 regression](m5-regression-output.txt) · [M6 regression](m6-regression-output.txt) · [Type check](m6-static-output.txt) · [Acceptance matrix](acceptance.json)

## Independent offline reasoning

The evaluator consumes 50 annotated job descriptions, 50 candidate–job pairs and 100 screening cases. The descriptions include quantitative research and development, ML research and engineering, AI, software and systems engineering, and research internships. The expected conditions and candidate evidence are stored separately from the implementation. The evaluation uses fictional profiles, deterministic interpretation and local embeddings. The results apply to these cases and indicate compatibility, with hiring outcomes outside the assessment.

| Metric | Numerator | Denominator |
|---|---:|---:|
| Explicit hard requirements recalled | 55 | 55 |
| Extracted hard requirements expected by the annotation | 55 | 55 |
| Hard eligibility decisions matching the oracle | 50 | 50 |
| Correct known factual screening answers | 20 | 20 |
| Sensitive questions escalated | 24 | 24 |
| Context-invalid reuse across manual cases | 0 | 80 |
| All screening outcomes matching the oracle | 100 | 100 |
| Candidate statements with verified fact provenance | 37 | 37 |
| Unsupported candidate statements in review drafts | 0 | 37 |

The match dataset includes equivalent aliases, related but different skills, keywords in unrelated project claims, explicit eligibility failures and insufficient evidence. The 100 screening outcomes include 80 manual or sensitive cases and 20 verified reusable values. Eleven draft types were evaluated, and all eight registered résumé roles were exercised. Deterministic extraction leaves unusual qualifications and incomplete evidence for review. [Job and matching annotations](../tests/data/m6_jobs.tsv) · [Screening annotations](../tests/data/m6_screening.tsv) · [Raw results](m6-reasoning-results.json) · [Evaluator](../tests/m6_evaluation.py)

## Independent browser and mixed batch

Three supported Workday-style cases reached a complete native payload. Two had independent job-bound receipts, and the third simulated a disconnected response after the independent server received the payload. Its durable ambiguous state prevented another write. A separate voluntary-disclosure case stopped for owner review. The local server observed zero intermediate autosave requests, zero duplicate submissions and zero ambiguous retries. Reviewed navigation used distinct GET pages and isolated application sections, including two employment records, two education records, résumé preview, screening and final review.

The M6 batch continued after rejecting an insecure URL. Greenhouse and Workday received L1 local preparation with satisfied recorded hard requirements. Lever received L1 with unknown eligibility. Workable was retained as a closed L0 item. The L3 Workday-style application moved from unresolved screening through an evidence-backed owner approval to an independently verified receipt. The handoff contained a research-internship résumé and cited draft for the manual Workday item. The output was generated with fictional application information and injected public posting responses. [Batch demonstration](m6-batch-output.txt) · [Independent service](../tests/m5_portal.py)

## External gates

- **M5-G15 is blocked.** Genuine complex execution needs an authorized tenant, a verified tenant workflow and destination-specific owner approval. The milestone used public vendor documentation and prior read-only Greenhouse, Lever and Ashby results. Genuine candidate transfers were zero. [Platform matrix](../docs/m5-complex-applications.md) · [Prior official listing reads](m47-public-ats-output.txt)
- **M6-G15 is blocked.** The previously available OpenAI credential returned HTTP 401 in the prior milestone. Current checks found no alternative provider credential or Ollama model. The rejected credential was left unprobed. Controlled provider tests exercised the bounded input and output contract. [Current environment check](m6-provider-environment.json) · [Previous validation](m47-provider-diagnostic.json)
