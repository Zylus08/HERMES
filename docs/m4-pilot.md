# M4 operating guide

## Run a synthetic rehearsal

From the repository in Windows PowerShell:

```powershell
New-Item -ItemType Directory -Force .hermes | Out-Null
$env:HERMES_DB = '.hermes\m4-rehearsal.sqlite3'
$hermes = '.\.venv\Scripts\hermes.exe'
& $hermes m4-seed
& $hermes list
```

Use a case `m4-00`, `m4-07`, `m4-11` or `m4-35` for the ordinary flow. Set `$id` to the application ID returned by `m4-seed`.

```powershell
$id = '<application-uuid>'
& $hermes prepare $id --interactive --review-seconds 30
& $hermes inspect $id
& $hermes review $id
& $hermes approve $id
& $hermes submit $id
& $hermes show $id
```

The review window displays the fictional application and remains open for the configured hold time. `prepare` has no submission path. On synthetic login fixture `m4-20`, select **Complete fixture challenge** in Chromium before the 120-second hold ends. The fixture’s saved session expires in 20 minutes and is encrypted and scoped to the application. Use `revoke-session $id` to invalidate it. MFA and CAPTCHA fixtures expose the same simulated owner checkpoint. True authentication or CAPTCHA challenges belong to the official site in a consenting pilot or manual handoff. Enter genuine credentials only on the official site.

For an unresolved question, use `intervention $id`. `record-answer $id .\answer.json` expects the exact question and a `ScreeningAnswer` with verified fact references and a valid timestamp. The correction applies only to that job. `m4-profile` displays synthetic fact IDs; `profile-schema` includes the screening schema. Use `prepare $id` to rediscover the form. Sensitive declarations stay in owner review. Use `reconcile $id` for an ambiguous result. It checks existing evidence without creating a second attempt.

For fixture `m4-31` you can opt into the offline classification provider. Pass the same provider configuration on preparation and execution so the authorization manifest is reproducible.

```powershell
'{"provider":"offline"}' | Set-Content -Encoding ascii .hermes\offline-provider.json
& $hermes prepare $id --semantic --provider .hermes\offline-provider.json
& $hermes review $id
& $hermes approve $id
& $hermes submit $id --semantic --provider .hermes\offline-provider.json
& $hermes usage $id
```

`provider-schema` describes the bounded OpenAI-compatible or Ollama configuration. An OpenAI-compatible base URL includes `/v1`. The remote configuration requires `allow_remote_labels` and reads a secret from a named environment variable. The offline suite needs no API key. `--limits` accepts JSON with `passes`, `transitions`, `stale_retries` and `seconds`.

## Inspect a genuine posting

```powershell
$url = 'https://job-boards.greenhouse.io/<board>/jobs/<id>'
& $hermes pilot-check $url --role software-engineering
& $hermes pilot-handoff $url
```

`pilot-check` uses the official read-only listing API, reports whether a locally imported and verified profile has the basic facts and a role résumé, and reports the current automation gate. Public posting text may lack typed match requirements, so a score with missing structured requirements stays in review. You can run the preflight with an empty personal profile. When a genuine application is ready for manual handling, `pilot-handoff $url --open` opens the verified posting/application URL in the owner’s normal browser. Complete it there and retain the confirmation yourself. HERMES does not attach files, store that normal browser session, send any application or mark a manual attempt verified.

## Before enabling a genuine automated pilot

Identify a consenting ATS test tenant and an owner-approved posting, role, destination, candidate data and explicit submission limit. Confirm the tenant permits automation, obtain any necessary scoped access individually, record origin and browser behavior, and prove upload, form validation and independent confirmation in that tenant. The M4 build contains no switch that turns synthetic browser selectors or receipts into live authorization. A platform-specific, reviewed live transport and confirmation adapter are required before an automated pilot.
