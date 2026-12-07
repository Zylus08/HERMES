# HERMES opportunity discovery

HUNTER searches reviewed employer sources or the exact public ATS board already identified by an original posting. It joins normalized openings to evidence-backed candidate matching and routes the result to local application review. Employer sources, watchlists and preferences are stored locally. Recommendation scores measure compatibility along the configured dimensions.

## Enroll an employer

```json
{
  "id": "example-labs",
  "name": "Example Labs",
  "website": "https://example.org/",
  "careers": "https://example.org/careers",
  "provenance": "https://example.org/careers",
  "aliases": ["Example Labs Research"],
  "recruiting_domains": ["example.org"],
  "sources": [{"kind": "greenhouse", "url": "https://job-boards.greenhouse.io/example-labs"}]
}
```

Replace the sample values with the exact confirmed employer and public source. A parent employer must be registered separately. Matching names alone do not merge employers, sources or applications. Confirm the official source and optionally record an exact recruiting domain before approving email association or preparing an email application.

```powershell
hermes discover register .\employer.json --confirm EMPLOYER-SOURCES-REVIEWED
hermes discover company example-labs
hermes discover review example-labs
```

| Source | Discovery method | Boundary |
|---|---|---|
| Greenhouse | Documented public Job Board list including content | Exact reviewed board and posting IDs. Global public API. |
| Lever | Documented public posting pages with bounded pagination | Exact global or EU board for the reviewed employer. |
| Ashby | Documented public published postings feed | Only explicitly listed jobs enter active recommendations. |
| SmartRecruiters | Documented public list and bounded same-company details | A credentialless public response is required. Restricted plans and postings fall back to manual search. |
| Official careers and hosted Workday or Workable surface | Credentialless HTML and JobPosting markup on the reviewed host | Honors robots directives and follows a bounded set of same-host posting links. JavaScript-only or access-restricted surfaces remain manual. |

The HTML connector does not use undocumented Workday endpoints, protected tenant accounts or employer API credentials. Discovery retains original source, canonical identity, published date and deadline when supplied, observed availability, job description and the latest successful check time. A complete public feed can report a removed listing. Errors, partial feeds and access restrictions cannot mark it closed. [Greenhouse API](https://docs.greenhouse.io/job-board.html) · [Lever Postings API](https://github.com/lever/postings-api) · [Ashby public job postings](https://developers.ashbyhq.com/docs/public-job-posting-api) · [SmartRecruiters endpoints](https://developers.smartrecruiters.com/docs/endpoints) · [Workable careers surfaces](https://help.workable.com/hc/en-us/articles/115012771647-Using-the-Workable-API-to-create-a-careers-page)

## Evaluate and prepare

```powershell
hermes applicant intake --file .\applications.txt --discover
hermes applicant alternatives <application-id>
hermes discover prepare <opportunity-id>
hermes applicant packet <new-application-id>
```

HERMES prepares the original when it remains available and directs restricted workflows to manual handoff. A closed, inaccessible or explicitly ineligible original can lead to reviewed alternatives at the exact employer. An unverified employer or unavailable source returns a review state and available handoff context. Use `--related` to list explicitly registered related employers separately. Distinct requisitions with matching titles remain separate and receive a possible-duplicate flag. Previously admitted opportunities are excluded.

Use `discover preferences --file <preferences.json>` to set `roles`, `role_priority`, preferred or excluded employers, excluded roles, `locations`, `employment`, `remote`, `internship_months`, `graduation_year`, `available_from`, `minimum_compatibility` and `unknown_for_review`. Unknown eligibility is labeled for review. A hard mismatch is listed with its evidence and excluded from eligible recommendations. Each recommendation exposes requirements, supporting facts, relevant projects, the role résumé, availability evidence and the applicable browser capability.

For a posting that explicitly solicits an email application at a registered recruiting domain, use `discover email-draft <application-id> --contact <contact-id>`. Review the destination and draft. To send it, follow the separate communication approval in the Gmail guide. [Communication quick-start](m7-communications.md)

An official ATS posting can identify its own public board when an employer registry entry is absent. That identity covers the board only. Recruiting domains and relationships with other employers require owner review. To add them, update the reported board identity with the reviewed employer information.

## Refresh a local watchlist

```powershell
hermes discover watchlist --add example-labs --every-minutes 360 --role software-engineering
hermes discover refresh --watch
hermes discover refresh --watch --run-minutes 120
hermes discover watchlist --remove example-labs
```

A single refresh checks enrolled watches that are due. The bounded `--run-minutes` option keeps a local process checking due entries until its time limit or an emergency stop. The command requires explicit watchlist enrollment and does not persist a background task beyond the process. Reads use a per-source cache, cooldown and failure backoff. A changed listing clears the affected application approval and cancels unadmitted email drafts. Active discovery never authorizes a submission or an email.
