# M12 owner activation checklist

Follow the release decision before importing genuine evidence or authorizing external writes. A rehearsal can use fictional data in a separate Windows database. Keep offline mode for local intake, preparation, and manual handoff. Use the same Windows account for production, backup, and restore. [M11.2 release decision](../reports/m112-aegis-final.md) · [External dependency register](../reports/m11-external-dependencies.md)

## Local setup

1. **Install or update HERMES.** Install security-serviced 64-bit Python 3.14 and Chrome Stable. This release was packaged on CPython 3.14.10. Back up an existing workspace before updating it, then run the installation commands below. [Python Windows releases](https://www.python.org/downloads/windows/) · [Wheel verification](../reports/m112-windows-package.md)
2. **Start Mission Control.** Run `.\start-hermes.ps1 -Python .\.hermes\owner-env\Scripts\python.exe -Database "$env:LOCALAPPDATA\HERMES\Owner\hermes.sqlite3" -NoOpen` under the owner account. Open the one-use link in Chrome on the same workstation. The API listens on `127.0.0.1:8765`. If the port is occupied, shut down the existing HERMES instance from System Health before restarting.
3. **Create the private workspace.** First create `$env:LOCALAPPDATA\HERMES\Owner` in the owner profile and check that the folder, backups, and original evidence are private and outside shared sync folders. Select a fresh database path for a new profile. For rehearsal, use `$env:LOCALAPPDATA\HERMES\Rehearsal\hermes.sqlite3` with a separate folder and fictional data.
4. **Import genuine candidate evidence after local certification.** In **Candidate Intelligence**, use **Import evidence document** and **Extract facts for review**. Choose the owner-approved local evidence files and inspect the staging summary.
5. **Verify candidate facts.** Read each claim’s underlying excerpt, select supported facts, explicitly resolve conflicts, and choose **Verify selected facts**. Refresh the review when the profile revision changes. Keep declarations that require owner judgment in the manual workflow.
6. **Register approved role-specific résumés.** Use **Reviewed PDF**, enter a recognizable label, select the exact target role, and choose **Register approved résumé**. In each application, confirm the chosen file and, for a browser manifest, its checksum.

```powershell
py -3.14 -m venv .hermes\owner-env
.\.hermes\owner-env\Scripts\python.exe -m pip install pip==26.3
.\.hermes\owner-env\Scripts\python.exe -m pip install --force-reinstall --constraint .\reports\m112-python314-constraints.txt .\.hermes\m112-wheel\hermes_career-0.1.0-py3-none-any.whl
.\.hermes\owner-env\Scripts\python.exe -m pip check
```

## Optional integrations

7. **Configure model assistance if needed.** In **Settings → Inference provider**, select the reviewed provider, model, and endpoint. Use the expected process environment variable for the API key where required. Review field-label disclosure before enabling it. Save the provider and use **Test saved provider**. Offline operation needs no paid API key.
8. **Pair the Chromium extension if needed.** Load the repository’s `extension` folder as an unpacked extension in Chrome or Edge. In **Settings → Browser capture pairing**, choose **Generate pairing token**, paste it into the extension, and verify that one owner-initiated capture enters Universal Intake. Use **Revoke pairing** when finished. [AXON and capture](AXON.md)
9. **Configure Gmail OAuth if needed.** In Google Cloud enable Gmail API for an authorized **Desktop app** OAuth client. In **Settings → Gmail OAuth**, select the downloaded client JSON, enter the exact expected owner mailbox, select capabilities, and complete Google's local consent screen.
10. **Review Gmail scopes.** Verify the connected address and each approved capability. Read maps to `gmail.readonly`, creating Gmail drafts maps to `gmail.compose`, and sending maps to `gmail.send`. Google’s compose scope includes sending permission. HERMES requires a separate send capability and exact owner grant for a send. Select only needed scopes. Read permission is needed to reconcile a sent copy. [Google Gmail scope definitions](https://developers.google.com/workspace/gmail/api/auth/scopes)
11. **Register a permitted ATS workflow.** Obtain employer or test-tenant approval for the exact posting, entry and allowed reads, employer and job identity, operations, expiry, and confirmation markers. In **Settings → Browser configuration → Register exact browser permission**, register the bounded JSON record. Use the documented browser permission fields. [Browser permissions](m47-owner-guide.md)

## Supervised pilot and recovery

12. **Import a small genuine batch when authorized.** Use **Universal Intake → Preview extraction**. Confirm the source, employer, role and exact destination, then select **Import reviewed selection**. Start with a handful of records. Leave unsupported records for manual handoff.
13. **Review one exact application manifest.** Open the application, choose **Prepare application** and **Inspect application form** where permitted, then **Review submission approval**. Verify employer, job and destination, current candidate revision, required answers, selected PDF checksum, and manifest digest. Correct material drift and start a new review before authorizing.
14. **Authorize one permitted submission attempt.** After confirming employer permission, choose **Approve exact submit**, then **Submit externally** and **Confirm external application submission** in the exact-dialog review. Run this pilot individually.
15. **Verify the resulting receipt independently.** Match the employer portal receipt or confirmation for that exact job, candidate and attempt. Record it according to its evidence level. An owner-reported reference remains distinguishable from a verified receipt.
16. **Handle ambiguous and unsupported outcomes.** Use **Interventions → Check recorded submission evidence** for the existing application attempt. Use **Reconcile with Gmail** on the exact message if connected with read scope. With missing independent evidence, leave the outcome unresolved and contact the authorized destination manually through its appropriate channel. Use the manual handoff for unsupported operations. Never replay a write to test whether it already happened.
17. **Revoke and stop.** Use **Settings → Activate emergency stop** and confirm to block new admissions. Review already-admitted work in System Health. Revoke application approvals, ATS permissions and extension pairing, and disconnect Gmail as appropriate. Use **System Health → Shut down HERMES** and wait for the console to exit.
18. **Back up and restore.** After stopping HERMES and its CLI workers, create a coherent SQLite backup with the backup API. Keep it in private encrypted storage. Restore a copy to a separate path under the same Windows account and check its facts, résumé metadata and attempt states before changing the primary database. Cross-account restore requires a separate migration and validation. [Backup instructions](#same-account-backup-example) · [Privacy evidence](../reports/m112-privacy-security.md)

## Same-account backup example

Run after shutdown. Create the private backup folder first and choose an unused filename.

```powershell
$source = "$env:LOCALAPPDATA\HERMES\Owner\hermes.sqlite3"
$backup = "$env:LOCALAPPDATA\HERMES\PrivateBackups\owner-2026-12-08.sqlite3"
@'
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

source, backup = (Path(value).resolve() for value in sys.argv[1:])
if backup.exists():
    raise SystemExit("Choose an unused backup path")
with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as current:
    with closing(sqlite3.connect(backup)) as snapshot:
        current.backup(snapshot)
        if snapshot.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise SystemExit("Backup integrity check failed")
'@ | .\.hermes\owner-env\Scripts\python.exe - $source $backup
```

Make a separate private copy of the backup. Launch that copy with `-Database` for the restore check, and leave any unresolved attempt in reconciliation.
