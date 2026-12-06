# HERMES M5–M6 owner guide

Use the installed `hermes` command on Windows under the account that owns the local database. The default is `%LOCALAPPDATA%\HERMES\hermes.sqlite3`. To use a separate workspace, pass `--db` before the command. HERMES uses Windows DPAPI for candidate data, approvals, browser sessions and drafts.

## Review candidate evidence and add a résumé

```powershell
hermes candidate import .\candidate-evidence.json
hermes candidate review <document-id>
hermes candidate conflicts <document-id>
hermes candidate approve <document-id> --revision 0 --claim 1 --claim 2
hermes candidate readiness
```

The import takes PDF, DOCX, Markdown, JSON or text. Use the indexes and revision from the review output. Add `--replace <claim-index>` to resolve a conflicting value explicitly. Use the conflicts view to inspect duplicate facts, conflicting grades, institutions, dates and roles, imprecise dates, ambiguous text and numerical achievements that need a separate source. Typed claims are only verified after approval. Unstructured documents can require a second source or manual verification with the existing profile editor.

```json
{
  "facts": [
    {"key": "education.0.school", "value": "Example University"},
    {"key": "education.0.degree", "value": "Bachelor of Science"},
    {"key": "education.graduation_year", "value": 2027},
    {"key": "project.0.summary", "value": "Built a reproducible event replay tool"},
    {"key": "skills", "value": ["Python", "Rust"]}
  ],
  "repositories": [
    {"name": "replay-tool", "html_url": "https://github.com/example/replay-tool", "language": "Rust"}
  ]
}
```

Use `candidate link <source-fact-id> uses-skill <skill-fact-id>` to connect a documented project to a verified skill. Other relationships include `produced`, `supported-by`, `demonstrates` and `part-of`. The review shows the extracted evidence location, raw file SHA-256 and a JSON pointer where applicable. `hermes setup` and `hermes register-resume <file.pdf> --label <label> --role <role>` remain available. Use `hermes show-profile` and the existing profile import to select registered PDFs for the owner profile. Each of the eight roles has a separately reviewable résumé selection.

## Process a batch

```powershell
hermes applicant intake --file .\applications.txt
hermes applicant match --batch <batch-id>
hermes applicant prepare --batch <batch-id>
hermes applicant review --batch <batch-id>
hermes report --batch <batch-id>
hermes applicant packet <application-id> --format html --output C:\private\packet.html
```

Intake records the posting, availability, source and capability. Unknown eligibility remains visible in the compatibility report. Supporting fact IDs, projects, original requirements and scoring explanations appear under `intelligence`. Change weights with `--weights <json-file>` using the keys `skill`, `eligibility`, `objective`, `experience` and `preference`. If a site supplies a shell or inaccessible listing, provide a local copy with `applicant prepare <application-id> --description <job.txt> --role <role>`. The application keeps the original employer and destination. A local description is excluded from remote provider hints.

```powershell
hermes resumes recommend <application-id>
hermes resumes tailor <application-id> --output C:\private\resume-draft.md
hermes draft cover-letter <application-id> --tone direct --length short --depth technical
hermes draft outreach <application-id> --language fr
```

These commands create local review drafts. Each has a unique ID and integrity hash. Drafts cite candidate facts and quote supported posting details separately from expressions of interest. English and French templates preserve the original wording of verified values. Prepare and separately register an approved PDF before using it in an application. Existing résumé registrations remain active until the owner updates the profile.

## Resolve a screening question

```powershell
hermes applicant work --batch <batch-id> --stage inspect
hermes interventions --screening
hermes screening review
hermes screening resolve <intervention-id> --reuse employer --answer Yes --fact <reviewed-fact-id> --days 30
hermes applicant prepare --batch <batch-id>
hermes applicant work --batch <batch-id> --stage inspect
```

`once` applies to the exact question on one application. `equivalent` also allows a supported paraphrase on that job. `employer`, `role` and `context` apply the selected scope while requiring the observed terms and field context to match. `never` records a local prohibition for the observed terms. Use `screening edit`, `screening expire <answer-id>` or `screening revoke <answer-id>` to manage the decision. Sensitive declarations and unsupported or materially changed wording require owner review in the portal.

For a permitted browser workflow, apply `applicant approve` to the current manifest digest and choose the appropriate fill or submit confirmation. Use `applicant work --stage fill` for guarded local review and `--stage submit` only after a separate exact submit approval. The packet supports `--resume <path.pdf>` and `--open` for manual completion. Exports are private local files. Keep them outside source control or in the configured `.hermes` workspace.

The optional provider classifier is available with `applicant match --configured-provider` and `applicant work --configured-provider`. Online reasoning requires a valid configured provider and consent to disclose bounded public labels. The offline extractor, matcher, screening and drafts work without those credentials. [Complex application and platform guide](m5-complex-applications.md)
