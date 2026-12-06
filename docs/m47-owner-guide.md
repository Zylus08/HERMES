# M4.7 applicant quick start

Run from `E:\HERMES` in PowerShell using your default local database or an explicit `--db` outside source control.

```powershell
$h = '.\.venv\Scripts\hermes.exe'
& $h setup
& $h profile-readiness
$batch = & $h applicant intake --file 'C:\path\application-links.txt' --role software-engineering | ConvertFrom-Json
& $h applicant report --batch $batch.batch
& $h applicant review --batch $batch.batch
```

`applicant intake` accepts files, multiple positional URLs and multiline text. It resolves public links, reports available scope and prepares a local checklist. A supported L1 manual handoff keeps verified answers, the application URL, résumé selection and unresolved questions.

```powershell
$app = '<application-uuid>'
& $h applicant handoff $app
& $h applicant export-resume $app 'C:\path\application-resume.pdf'
& $h applicant handoff $app --open
& $h applicant manual-confirm $app --reference '<confirmation-reference>' --source 'Employer confirmation page'
```

The export command writes to a new file. The owner-reported receipt remains distinct from verified browser evidence and protects the workflow from an accidental repeat.

## Opt into an approved browser workflow

Before enrolling a browser workflow, obtain permission evidence for the actual operation and destination. Record the applicant posting and entry URLs, exact same-origin pages/assets allowed for inspection, the posting identity, permitted browser operations, and an expiry date. For L3, document the job-bound confirmation element and reference format. The actual application POST is discovered later from the rendered native form. API credentials and a preconfigured POST endpoint are unnecessary for this operator.

```powershell
& $h applicant permission schema
& $h applicant permission register 'C:\path\reviewed-browser-permission.json' --confirm BROWSER-PERMISSION-REVIEWED
$batch = & $h applicant intake --file 'C:\path\permitted-links.txt' --role software-engineering | ConvertFrom-Json
& $h applicant work --batch $batch.batch --stage inspect --hold 10
& $h applicant review --batch $batch.batch
```

The batch visits only currently enrolled browser items with independent capability records. After reviewing an application, grant fill consent for its exact digest. The default workspace is visible. `--hold` keeps it open for the configured review interval.

```powershell
& $h applicant approve $app --manifest '<reviewed-sha256>' --confirm FILL-REVIEWED-FORM
& $h applicant work $app --stage fill --hold 60
& $h applicant report $app
```

Use `--interactive-auth` only on a visible permitted authentication workflow. The guarded workspace can hold and restore exact host/app cookie checkpoints. For an unsupported sign-in, CAPTCHA, MFA, cross-origin page, or autosave flow, use manual handoff. `applicant revoke-session <id>` invalidates the local checkpoint and consent. `applicant pause <id>` stops that item and invalidates its grant. `applicant resume <id>` requeues a new review. Single or mixed batches can continue without waiting for another application’s intervention.

For **one explicitly authorized live submission**, ask the owner to approve the exact prepared digest with submission scope only after a consenting tenant and independent site behavior have been verified. `work --stage submit` can forward an actual application. It will not retry an unresolved attempt.

```powershell
& $h applicant approve $app --manifest '<reviewed-sha256>' --confirm SUBMIT-REVIEWED-FORM
& $h applicant work $app --stage submit
& $h applicant report $app
& $h applicant reconcile $app
```

For a batch, `applicant approve --batch <uuid>` accepts repeated `--manifest <app-id>=<sha256>` flags for each explicitly reviewed item. `applicant work --batch <uuid> --stage fill` or `--stage submit` advances authorized items only. `hermes stop` is the global emergency stop. A request already admitted can remain in flight. The M4.6 static transport is still available through its separate `live-capability`, `prepare --live` and `execute` commands when that workflow is appropriate and granted.

## Configure model assistance

Use `hermes provider configure` and `hermes provider test` locally. The optional `--network` diagnostic sends one fictional hint. Put a valid provider key in your local environment, using `OPENAI_API_KEY`, `GROQ_API_KEY` or `GEMINI_API_KEY` for the applicable official provider. The standard keys are restricted to their official origins. Select a model that supports structured JSON output. To use Ollama, have the service running locally with the chosen model installed, then choose its loopback OpenAI-compatible endpoint. Rerun `provider test --network` before passing `--configured-provider` to browser work. The current OpenAI diagnostic is blocked by HTTP 401, so the deterministic path remains available. [Groq OpenAI compatibility](https://console.groq.com/docs/openai) · [Gemini OpenAI compatibility](https://ai.google.dev/gemini-api/docs/openai) · [Ollama compatibility](https://docs.ollama.com/api/openai-compatibility)
