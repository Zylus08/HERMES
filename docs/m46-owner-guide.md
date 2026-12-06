# M4.6 owner quick start and first genuine application

Run the following from `E:\HERMES` in PowerShell. The default database is under `%LOCALAPPDATA%\HERMES`. Store candidate documents and local configuration outside the repository.

```powershell
$h = '.\.venv\Scripts\hermes.exe'
& $h setup
& $h profile-readiness
& $h provider configure
& $h provider test
```

The setup wizard accepts PDF variants, flags proposed claims for review, and asks for role, location, availability, employment, work authorization and screening preferences. `profile-readiness` identifies missing basics and registered résumés by role without printing values. Work authorization stays sensitive and needs manual review when asked on a live form. The wizard’s mode preference cannot grant a tenant write. The offline provider can run with no credentials. Give the provider configuration the name of an environment variable rather than its value. Test a configured external inference endpoint only with `provider test --network`; the test sends a short fictional label. The documented OpenAI probe returned HTTP 401 in this environment. Replace or correct the OpenAI project credential or configure a working approved provider if you want model assistance. [Probe result](../reports/m46-provider-diagnostic.json)

## Real links you can use now

```powershell
$url = 'https://job-boards.greenhouse.io/<board>/jobs/<id>'
& $h resolve $url
& $h enqueue --scope LIVE_READ_ONLY --resolve --file 'C:\path\applications.txt'
& $h preflight --batch '<batch-id>'
& $h pilot-check $url --role software-engineering
& $h pilot-handoff $url --open
```

`resolve` and batch preflight follow a small number of public redirects and identify an official ATS link when unambiguous. A supported posting can be inspected without giving HERMES an owner profile. An unsupported landing link stays a manual handoff. Complete the employer’s form in your own browser if automation permission or a compatible transport is absent. Preserve the official receipt yourself.

## Prepare a permissioned first genuine application

Collect the following before sending any candidate data:

1. A dated permission record from the ATS/tenant or employer covering this exact automated workflow, including whether upload and submit are allowed. Record the employer or consenting test tenant, scope, restrictions and permission expiry.
2. The actual published listing and separately observed static applicant form and submit URLs, all on one eligible public HTTPS hostname. Capture the real field labels, active opening signal, job identity, limits and documented receipt element or format. An ordinary hosted Greenhouse, Lever, Ashby or SSO form does not fit this transport automatically.
3. A currently verified owner profile and approved PDF for that role, with verified answers and no unknown mandatory or sensitive declarations requiring a manual decision.
4. A separate, explicit owner decision for that exact application and destination after reviewing the prepared manifest. The live project acceptance gates still require an independently attributable response from a consenting external tenant.

Use the command schema to prepare the capability file from the tenant’s observed behavior. Keep it outside source control. The field `operations` must include `LIVE_PREPARE` and the actual permitted write scope if a submission is contemplated. The [expired example](m46-capability.example.json) illustrates the format and cannot be registered as current permission.

```powershell
& $h live-capability schema
& $h live-capability register 'C:\path\reviewed-tenant-capability.json' --confirm PERMISSION-REVIEWED
$queued = & $h enqueue --scope LIVE_SUPERVISED_SUBMIT 'https://<consenting-employer>/<job>' | ConvertFrom-Json
$id = $queued[0].id
& $h prepare --live $id
$review = & $h review --live $id | ConvertFrom-Json
$review
```

Review the destination, employer, requirements, PDF hash, answers, scope and consent. Preparation does not transmit any application values. If only preparation is permitted, enqueue with `--scope LIVE_PREPARE` and stop after review. If permission later changes, update the capability and use `live-scope $id LIVE_SUPERVISED_SUBMIT`, then prepare and review again.

Once you separately authorize this exact genuine application and the tenant permits it, these are the effectful commands:

```powershell
& $h approve --live $id --manifest $review[0].application.manifest --confirm-live ALLOW-LIVE-TRANSFER-AND-SUBMIT
& $h execute $id
& $h report $id
```

`execute` can send one genuine POST. `report` lists the receipt only when the exact tenant response provided it. If the result is ambiguous, use `reconcile --live $id` and obtain independent evidence from the tenant. Do not start another application as a workaround for an uncertain submission.

## Authorize a batch and manage interventions

Use `LIVE_BATCH_AUTHORIZED` only for separately permitted tenant batch workflows. After `prepare --batch $batch` and `review --batch $batch`, pass the reviewed manifests explicitly. The grant uses only those destinations, role categories and registered variants and invalidates a changed manifest.

```powershell
& $h approve --batch $batch --manifest '<application-uuid>=<sha256>' --max-count 1 --minimum-score 85 --minutes 30 --category factual --confirm-live ALLOW-LIVE-TRANSFER-AND-SUBMIT
& $h execute --batch $batch
& $h interventions
& $h report --batch $batch
& $h stop
```

Repeat `--manifest` for each reviewed item and `--category` for each permitted answer category. `resume <id>` returns an unattempted intervention to preparation after review. Revoke a live owner grant with `revoke --live <grant-id>` or a capability with `live-capability revoke <capability-id>`. Use `privacy retention --days <n>`, `privacy prune`, and `privacy inspect-log <path>` for operational hygiene. `privacy delete-owner-data --confirm DELETE-OWNER-DATA` removes owner profile revisions, registered owner documents, staging and private live manifests/receipts from the application database. It keeps audit tombstones, permitted tenant records and source or backup files outside HERMES.
