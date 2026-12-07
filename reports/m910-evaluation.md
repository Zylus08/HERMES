# HERMES M9–M10 verification

## Baseline, build and launcher

The final release suite passed 160 Python tests, including the 145 original identities, actual Chromium capture, Windows OCR, and the unified dashboard walkthrough. All three frontend unit tests passed. [Release regression](m910-release-output.txt) · [Frontend tests](m10-frontend-output.txt).

The first complete baseline collected 145 tests. It returned 144 passes and one failure because the final assertion in the browser batch test assumed the whole batch ran before a scheduled retry became due. The revised assertion sets the test clock to just before the recorded retry. Production retry timing stays the same. The preservation run passed all 145 baseline identities and seven AXON checks present at that point. [Initial run](m910-baseline-output.txt) · [Preservation run](m9-regression-output.txt).

The bundled React build compiled with TypeScript and Vite. The frontend unit suite covers the manual handoff URL boundary, date-only rendering and the distinction between verified and unverified submissions. The actual PowerShell launcher served the built application, rejected a second process on the occupied port, consumed a one-use link and stopped cleanly through the authenticated dashboard shutdown action. A locally built wheel contained the production bundle and Windows OCR script. [Frontend tests](m10-frontend-output.txt) · [Launcher smoke test](m10-launcher-output.json) · [Packaged assets](m10-package-output.json).

## AXON evaluation

The frozen corpus contains 20 input patterns applied to five distinct fictional employer and role groups. Two groups, covering 40 cases, were held back from implementation tuning. The holdout shares the input patterns and measures generalization across entity names and values. It provides limited evidence about novel phrasing, languages and genuine social content.

| Measure | All cases | Held-back cases |
| --- | ---: | ---: |
| Employer fields, precision and recall | 95/95 each | 38/38 each |
| Role fields, precision and recall | 105/105 each | 42/42 each |
| Application links, precision and recall | 90/90 each | 36/36 each |
| Explicit professional contacts | 10/10 | 4/4 |
| Exact opportunity routes | 100/100 | 40/40 |
| Correct opportunity counts in multi-item cases | 20/20 | 8/8 |
| Cases escalated for review | 30/100 | 12/40 |
| Incorrect role-to-link observations, invented application URLs or invented contact addresses | 0 observed | 0 observed |

Source evidence offsets supported the extracted assertions in all 100 cases. The mixed 18-opportunity contract exercised three supported ATS host patterns, a Workday-style controlled posting, LinkedIn and X owner text, exact email instructions, multi-role separation, unsafe input, expired and ineligible outcomes, unknown destinations and three repeated application identities. Screenshot extraction was exercised in a separate test with a real Windows OCR engine reading a fictional raster image. [Frozen corpus](../tests/data/m9_patterns.json) · [Per-case results](m9-extraction-results.json) · [Metrics](m9-extraction-metrics.json) · [Focused test output](m10-contract-output.txt).

An unpacked extension in actual Chrome for Testing opened its action popup over a controlled HTTPS article. The browser identified the visible links, omitted a hidden link, staged only the selected application link, and rejected an attempt after pairing revocation. Existing applications remained unchanged. [Browser capture test output](m9-extension-output.txt) · [Unpacked capture test](../tests/test_m9_extension.py).

## NEXUS verification

Playwright launched the built frontend from FastAPI and checked session bootstrap, primary navigation, global search, mixed intake and filtering, application review, a recorded recruitment outcome, candidate fact import and deliberate profile revision, deadline review, emergency stop, extension pairing, and mobile navigation. The authenticated API checks covered DNS-rebinding Host validation, wrong Origin and CSRF rejection, upload bounds, unsafe file names, record scope and owner-data deletion. The controlled applicant and Gmail checks used independently implemented services. They exercised exact review, stale manifest and profile changes, interruption after an application request, reconciliation, and a single approved send. Unauthorized and duplicate writes were rejected in those tests. The separate task tests covered cancellation and restart classification. [Focused verification](m10-contract-output.txt) · [Authority verification](m10-authority-output.txt) · [Release regression](m910-release-output.txt) · [Acceptance matrix](acceptance.json).

The unified browser walkthrough imported 18 fictional inputs as 19 opportunities because one post contained two roles. It reviewed an ambiguous employer, used a Workday-style manual handoff, staged an OCR image, drafted a platform message and an email application, reviewed exact send and application consent, resolved a screening intervention, retrieved same-employer alternatives, reconciled an unverified application, and reopened the persisted workspace after shutdown. The test exposed an assumption in employer-feed matching that required application URLs for email-only and outreach jobs. Matching now skips the public-feed comparison for those records. [Unified browser walkthrough](m910-journey-output.txt) · [Intake and discovery follow-up](m910-intake-discovery-output.txt).

These screenshots show the actual production UI against a controlled fictional database.

- [Mission Control desktop](nexus/nexus-mission-control.png)
- [Universal Intake and review](nexus/nexus-intake.png)
- [Application operations](nexus/nexus-application.png)
- [Mission Control mobile](nexus/nexus-mobile.png)
- [Mixed intake walkthrough](nexus/nexus-mixed-workflow.png)

The intervention workspace has representative browser coverage of screening and deadline decisions. Its full category-by-category browser matrix remains open. Genuine public board reads from M8 remain documented separately. Genuine LinkedIn and X access, genuine Gmail consent and sending, genuine ATS submissions, and live model inference require the corresponding owner permission and provider configuration. [External dependency register](../docs/m910-dependencies.md).
