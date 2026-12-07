# HERMES Mission Control

## Launch on Windows

From the repository in PowerShell, set up the environment once with Python 3.12 and Chrome or Edge installed.

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e '.[test]'
~~~

Start the local product.

~~~powershell
.\start-hermes.ps1
~~~

The launcher uses the repository environment first, validates the Windows dependencies, binds to `127.0.0.1:8765` and opens a one-use dashboard link in your default browser. The session lasts eight hours or until the local process stops. Use `-NoOpen` to copy the short-lived launcher link from the console. An occupied port causes startup to stop with an error. The launcher leaves the existing process alone.

**System Health → Shut down HERMES** and Ctrl+C in the launcher both stop the local process. Restart from PowerShell if the authenticated browser session expires. Queued tasks remain in SQLite. Inspect the operation ledger before taking any additional action after an interrupted external operation.

## First run

1. In **Candidate Intelligence**, import an evidence document, inspect its claims and verify selected facts. For example, a JSON evidence document may contain `{"facts":[{"key":"skills","value":["Python"]}]}`. Register reviewed PDF résumés for the appropriate roles. Conflicts require an explicit choice against the current profile revision.
2. In **Universal Intake**, paste one or several HTTPS links or paste recruitment text. For LinkedIn or X, include the original page URL and the visible text. You may import a recruitment screenshot or use the unpacked extension described in [AXON](AXON.md).
3. Preview extraction. Confirm the role, employer, routing and exact destination. Select the items to import. Intake may resolve public links and create local application plans. It carries no consent for external writes.
4. In **Applications**, open a prepared record. Use the manual handoff when the destination lacks a current browser permission. Backend-enforced L2 fill and L3 submit require an up-to-date manifest and reviewed employer permission for that operation. Review the destination, answers, selected document, revision, and digest before approval. A browser fill session closes after its configured review window. Use manual handoff when a portal requires an interactive account, password, CAPTCHA, signed link or a workflow outside the approved permission.
5. In **Interventions**, review evidence, record an approved screening answer within its supported scope, reject uncertain inferences or defer the item. Sensitive declarations remain owner-operated.
6. Use **Discovery** to register an employer with its verified official website and careers page. Select a current public board or use the reviewed employer careers site. Configure a watch interval and refresh due watches on demand. Use **Communications** to review mail and exact drafts, **Deadlines** for the local calendar, and **Analytics** for persisted counts and their denominators.

## Optional configuration

| Capability | Owner configuration |
| --- | --- |
| Offline extraction, local drafting and manual handoff | No service key. Verify candidate facts and upload a reviewed résumé when needed. |
| Browser operator | Configure Chrome, Edge or Playwright Chromium. Import a dated permission record that matches the exact job, entry and approved reads. Provide employer permission evidence, permitted operations and confirmation markers where applicable. |
| Browser capture | Load the `extension` folder unpacked in Chrome or Edge. Generate the 60-minute capture token in Settings and paste it into the extension. |
| LinkedIn | Paste, upload or explicitly capture visible evidence. Open the original page for owner-controlled outreach. |
| Optional single-post X API read | Configure an entitled app-only token in `HERMES_X_BEARER_TOKEN` before launching. |
| Gmail | Enable Gmail API for an authorized Google Cloud Desktop OAuth client. In Settings choose the client JSON, expected owner email and `read`, `draft` and/or `send` as needed. Complete Google’s consent screen. Read scope is needed for independent sent-copy reconciliation. |
| Model assistance | Offline is the default. Review the provider endpoint and model name in Settings. Remote endpoints use HTTPS on port 443. Official API keys are restricted to their official origin. Use a dedicated `HERMES_*_KEY` variable for a custom endpoint. Ollama uses credential-free loopback. Remote assistance requires explicit field-label disclosure consent. The diagnostic confirms the selected configuration. |
| Employer watchlist | Register verified employer identities and public sources. Owner-triggered refresh respects existing cooldowns. |

Email drafts can be created offline. A Gmail draft, a send approval and an actual external send are separate actions. A documented Gmail or browser receipt is verified only through the existing execution ledger. Owner-entered references use an owner-reported status. Capture tokens, Gmail OAuth secrets and API credentials are never stored in browser local storage.

## Local development and packaging

The production React build is bundled as package data so the normal launch does not require Node. To rebuild, use Node at the version supported by Vite.

~~~powershell
npm --prefix .\frontend ci
npm --prefix .\frontend test
npm --prefix .\frontend run build
.\start-hermes.ps1 -Database .\.hermes\development.sqlite3
~~~

The frontend uses the same FastAPI origin for development checks. Rebuild after frontend changes. This keeps browser verification on the same session, Host and CSRF boundaries as the packaged application. [Vite guide](https://vite.dev/guide/).

For a fresh installation, use a dedicated Windows Python virtual environment and install the built HERMES wheel. The packaged browser assets require no Node installation at runtime. To uninstall, shut down HERMES and remove its Python distribution from that environment with `python -m pip uninstall hermes-career`. Review the database, backups and exports before removing any data. Remove the unpacked extension separately in the browser's extension manager. [Wheel verification](../reports/m11-packaging.json)

AXON and NEXUS add tables to the existing versioned SQLite database without replacing it. The main data is still under the owner’s Windows DPAPI identity. The default database is `%LOCALAPPDATA%\HERMES\hermes.sqlite3`. Override it using `-Database` or `HERMES_DB`. Before upgrading, shut down HERMES and any CLI workers, then make a coherent SQLite backup in a private folder, using SQLite’s backup utility or copying the main file together with any retained WAL files after a clean shutdown. Keep backups under the same Windows identity or plan a reviewed export before changing accounts or machines. Restore a copy to a separate path to check it before replacing the working database. Shut down NEXUS before invoking the CLI’s existing owner-data deletion so no worker can write results after deletion.

## Architecture

The browser shell is served as production assets from the same loopback origin as the API. An expiring launcher token in the browser URL fragment opens an HttpOnly, SameSite Strict session. Exact Host and Origin validation and a session-bound CSRF token protect mutations. FastAPI bounds JSON requests and returns only authenticated views, typed actions and specific evidence downloads. The separate extension origin can stage a capture with its own revocable token.

A single queue stores task state in SQLite, encrypts payloads and outputs, and invokes the existing Applicant, Liaison, Sentinel, HUNTER and candidate services. External action authorization remains with those services at admission. If an external operation was interrupted, restart exposes reconciliation evidence and does not automatically replay it. The application is intentionally bound to loopback and uses the working Windows user as its local trust boundary.
