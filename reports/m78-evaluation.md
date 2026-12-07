# HERMES M7–M8 verification

Run date 2026-12-07 in the owner’s time zone. The baseline was the M6 implementation at e389dbe0574f1aaf56a63a6e5e9026344a7e0fe5 and evidence at 48c26b4921b91e82b5dec5d98225fc546a65b910. The M7 implementation is cf3c7f2a0fced995e5f46830349866176cd07781. The M8 implementation is 4a31d2531bfc649f78fb6a0e80919d8ec4e440be.

## Regression and acceptance

| Check | Observed result |
|---|---:|
| Reproduced M6 regression baseline | 115/115 |
| M7 full regression | 134/134 |
| M7 final controlled communication cases | 19/19 |
| M8 full integrated regression | 145/145 |
| Final M8 controlled discovery checks | 11/11 |
| Final affected communication and discovery suite | 30/30 |
| Baseline identities preserved in both milestones | 115/115 |
| M7 identities preserved after discovery integration | 134/134 |
| Static analysis | 47 source files passed |
| M7 and M8 acceptance gates | 31 passed, 2 blocked |

The first controlled M7 run exposed a nested SQLite write transaction and a numeric message reference that was being mistaken for a possible deadline. The verified implementation reuses the initialized ledgers, keeps write transactions at their admission boundaries and requires a temporal signal before producing a deadline. M8’s initial evaluation exposed that bare HTTPS homepages needed canonical slash normalization. The final registration path normalizes those URLs before validation. The final affected suite also distinguishes a deadline to book an interview from evidence of a scheduled meeting. [Baseline](m78-baseline-output.txt) · [M7 regression](m7-regression-output.txt) · [M7 controlled checks](m7-contract-output.txt) · [M8 regression](m8-regression-output.txt) · [Final affected suite](m78-final-contract-output.txt) · [Static analysis](m78-static-output.txt) · [Acceptance matrix](acceptance.json)

## Independent annotated reasoning

| Metric | Observed |
|---|---:|
| Recruitment classification macro F1 | 1.00 across 20 categories |
| Classification accuracy | 120/120 |
| Classified outside unknown | 114/120 |
| Flagged for human review | 18/120 |
| High-confidence association precision | 30/30 |
| High-confidence association recall | 30/30 |
| Automatic association coverage | 30/60 |
| Explicit deadline extraction accuracy | 32/32 |
| All deadline outcomes matching annotations | 60/60 |
| Discovery scenarios matching annotations | 20/20 |
| Ranked opportunity provenance | 21/21 |
| Confirmed closed opportunities ranked active | 0 |
| Hard-ineligible opportunities presented as eligible | 0 |

Fixtures use fictional messages, dates, candidate evidence and employer boards. Annotations are separate from the code. The communication set includes forwarding, ambiguous and unrelated subjects, similar titles, authenticated and untrusted sender domains, identifier collisions and earlier message timestamps. The deadline set includes ranges, relative periods, changed dates and unresolved time zones. The discovery scenarios cover explicit mismatches, unknown eligibility, closed or unavailable sources, exact duplicates, same-title requisitions and empty result sets. These scores describe the annotated fixtures. [M7 raw results](m7-reasoning-results.json) · [M8 raw results](m8-discovery-results.json)

## Independent controlled services

The integrated rehearsal used separate localhost job-board and Gmail contract services. An active eligible opening was prepared, a closed opening yielded two same-employer alternatives, and an ineligible opening produced a documented explanation. A restricted opening went to manual handoff. An exact duplicate coalesced, and an ambiguous employer name required review.

An explicitly solicited email application was prepared with an approved PDF and independently verified from the local sent copy. A separate evidence-backed recruiter draft remained in review. The fixture service received exactly one authorized email request in the rehearsal. Later messages established an acknowledgement, technical assessment, scheduled interview and rejection. One unrelated mail item was discarded, one ambiguous association reached review and two calendar items were exported. A restarted process resumed mailbox pagination. The discovery checks also verified a cross-source URL alias, applicant approval invalidation when the destination changed and cancellation of associated unadmitted email drafts. [Discovery contract](m8-contract-output.txt)

Controlled contract checks covered missing grants, count limits, draft-only access, account mismatch, modified recipients, documents or content, expiry, revocation, local stop, executable attachments, crash before and after admission, duplicate attempts and a lost response. The lost response was reconciled by stable message identity and exact sent-copy verification. Tested unauthorized sends, duplicate sends, ambiguous blind retries and unapproved mailbox mutations were zero. Approved résumé attachment verification used the registered SHA-256 and exact sent-copy comparison. [Integrated demonstration](m8-integrated-output.txt) · [Gmail contract fixture](../tests/m7_api.py) · [Public board contract fixture](../tests/m8_public_service.py)

## Genuine external evidence

The production discovery reader performed credentialless public GETs. It observed 18 published openings on Greenhouse, 16 on Lever, 72 on Ashby and 2 on SmartRecruiters, for 108 published records across four boards. It sent no candidate data. Workday, Workable and employer HTML behavior were exercised on controlled markup, with manual handoff for access restrictions and client-rendered surfaces. [Public discovery output](m8-public-discovery.json) · [Source capability guide](../docs/m8-discovery.md)

**M7-G03 genuine Gmail connection** requires a Google Cloud project with the Gmail API enabled, Desktop OAuth JSON, configured OAuth consent and an authorized mailbox owner. **M7-G14 genuine authorized send** also requires the send scope, a reviewed recipient and exact manifest, and separate owner permission for the real test message. The read scope is needed to verify the sent copy independently. Neither Gmail gate was exercised against a real mailbox. The prior rejected model credential was not probed again. [Exact Gmail configuration](../docs/m7-communications.md)
