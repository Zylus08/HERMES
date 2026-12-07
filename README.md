# HERMES

HERMES is a Windows-first, local career application engine by Saksham Mishra. Mission Control lets you review mixed opportunity sources, prepare applications and outreach, and track recruitment outcomes from your browser. Guarded Chromium assistance and external communication require the corresponding permission and exact owner approval.

## Installation

Use Python 3.12 and an installed copy of Chrome or Edge. From PowerShell in the repository:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e '.[test]'
```

If `py -3.12` is unavailable and `python --version` reports 3.12, use `python -m venv .venv`. Chrome is the default. Pass `--channel msedge` before the command to use Edge. For Playwright-managed Chromium, install it with `python -m playwright install chromium` from the virtual environment and use `--channel chromium`.

## Launch Mission Control

~~~powershell
.\start-hermes.ps1
~~~

See the [owner quick-start and recovery guide](docs/NEXUS.md) and the [AXON intake and browser capture guide](docs/AXON.md).

## Run the CLI fixture workflow

```powershell
New-Item -ItemType Directory -Force .hermes | Out-Null
$env:HERMES_DB = '.hermes\demo.sqlite3'
.\.venv\Scripts\hermes.exe demo --approve-mock
```

The demo seeds a synthetic profile with two résumé variants, queues three fixture URLs, prepares the forms, records explicit supervised approvals and verifies each independent fixture receipt. Check each result for `SUBMISSION_VERIFIED` and an `evidence.reference` beginning with `HERMES-`. Omit `--approve-mock` to stop at `APPROVAL_REQUIRED`, then use `review <id>`, `approve <id>` and `run <id>`. Re-running the demo against the same database returns the same application IDs. Use a fresh `HERMES_DB` path for a new run.

### Queue and track

```powershell
.\.venv\Scripts\hermes.exe enqueue 'https://job-boards.greenhouse.io/<board>/jobs/<id>'
.\.venv\Scripts\hermes.exe enqueue --file .\urls.csv
.\.venv\Scripts\hermes.exe enqueue --clipboard
.\.venv\Scripts\hermes.exe run
.\.venv\Scripts\hermes.exe list
.\.venv\Scripts\hermes.exe show <application-id>
```

`enqueue` accepts multiple positional URLs and multiline strings. CSV uses a `url` header, UTF-8 JSON accepts an array or a `urls` array property and TXT uses one URL per line. Supported genuine links need a direct posting ID. Board home pages, employer short links and unsupported hosts cannot trigger browser navigation. A result may carry structured posting data and a `live-form-execution-disabled` reason. `stop` pauses queue processing and blocks further submission admission. `start` clears it. `intervention <id>` displays an unresolved question for review. `cancel <id>`, `resume <id>` and `reconcile <id>` operate on their respective checkpoints. Reconciliation checks existing evidence without resubmitting.

### Candidate records and policy

The default database is `%LOCALAPPDATA%\HERMES\hermes.sqlite3`. Keep personal source files and exports outside version control. `stage <path>` extracts bounded PDF, DOCX, Markdown, JSON or TXT into a private review record. `show-stage <id>` displays the staged text and proposed claims. `show-profile` emits the current private values and `profile-schema` shows the import schema. Review and edit a copy with explicit fact sources and verification timestamps, then `import-profile <path>` against its original revision. `register-resume <path> --label "Software résumé" --role software-engineering` returns a résumé entry for use in the next profile revision. Synthetic fixtures use a separate profile and résumé namespace.

`SUPERVISED` is the default. `COPILOT` stops at form completion. An `AUTONOMOUS` fixture requires a standing grant provided with `grant <path>` using the fields below. Use the target application's `batch` ID and the appropriate synthetic résumé ID from `review`. The engine supports only `mock.hermes.invalid` as a standing grant domain in this release. `revoke <grant-id>` invalidates a grant. Flipping a stop or revocation after a request has been admitted cannot undo it.

```json
{
  "batch": "<batch-uuid>",
  "domains": ["mock.hermes.invalid"],
  "roles": ["software-engineering"],
  "minimum_score": 85,
  "resumes": ["<resume-uuid>"],
  "categories": ["factual", "relocation", "availability"],
  "max_count": 1,
  "expires_at": "<future-ISO-8601-with-timezone>",
  "allow_submit": true
}
```

### Verification and design

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

- [Architecture](docs/architecture.md)
- [Threat model](docs/threat-model.md)
- [Official platform research](docs/platform-feasibility.md)
- [Mock ATS cases](docs/mock-portals.md)
- [M0–M12 roadmap](docs/roadmap.md)
- [Machine-readable acceptance matrix](reports/acceptance.json)
- [M4 browser intelligence](docs/m4-browser.md)
- [M4 ATS compatibility](docs/m4-live-ats.md)
- [M4 rehearsal and live preflight](docs/m4-pilot.md)
- [M4 results](reports/m4-evaluation.md)
- [M4.6 owner quick start and genuine pilot procedure](docs/m46-owner-guide.md)
- [M4.6 operational gap audit](docs/m46-operational-audit.md)
- [M4.6 live capability architecture](docs/m46-live-architecture.md)
- [M4.6 security review](docs/m46-security.md)
- [M4.6 verification and blockers](reports/m46-evaluation.md)
- [M4.7 browser-native workflow](docs/m47-owner-guide.md)
- [M4.7 architecture](docs/m47-browser-architecture.md)
- [M4.7 platform capability matrix](docs/m47-platform-matrix.md)
- [M4.7 security review](docs/m47-security.md)
- [M4.7 verification evidence](reports/m47-evaluation.md)
- [M5 platform matrix and complex workflows](docs/m5-complex-applications.md)
- [M5–M6 owner quick-start](docs/m6-owner-guide.md)
- [M5–M6 security review](docs/m56-security.md)
- [M5–M6 verification evidence](reports/m56-evaluation.md)
- [M7 Gmail, recruiter communications and lifecycle guide](docs/m7-communications.md)
- [M8 employer discovery, alternatives and watchlists](docs/m8-discovery.md)
- [M7–M8 verification evidence](reports/m78-evaluation.md)
