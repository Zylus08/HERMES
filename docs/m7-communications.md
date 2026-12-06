# HERMES communication intelligence

Liaison registers reviewed recruiter contacts, generates local drafts from verified candidate facts, and binds a send to one account, message, recipient set, opportunity, profile revision and attachment manifest. Sentinel stores scoped Gmail history checkpoints, relevant classification evidence, association decisions, deadlines and recruitment lifecycle events in the existing SQLite database. Candidate materials, credentials and private mail evidence use Windows DPAPI.

## Connect an owner mailbox

1. In a Google Cloud project you control, enable the Gmail API and configure the OAuth consent screen. For an external app in testing, add the intended mailbox owner as a test user. Workspace administrators may need to allow the app for the organization.
2. Create an OAuth client of type **Desktop app** and download its JSON. Keep it outside the checkout. Enable the requested Gmail scopes in the consent configuration. Google may require verification for external production use of sensitive or restricted scopes.
3. Run the read-only connection below on the owner’s Windows desktop. Review the consent prompt in your normal browser. HERMES uses a temporary loopback callback, state validation and S256 PKCE, then verifies the Google identity and Gmail mailbox address.

```powershell
hermes gmail connect C:\private\google-desktop-client.json --email owner@example.org --capability read
hermes gmail status
hermes gmail sync --lookback 30 --pages 5
```

`read` requests `gmail.readonly`. `draft` requests `gmail.compose`, whose Google scope also permits sending. HERMES enables only draft creation for that selection. `send` requests `gmail.send` and enables the independently approved execution command. Add capabilities explicitly when connecting. Select both `read` and `send` for sent-copy reconciliation. The connector refreshes access tokens as needed. Google-issued test-mode refresh tokens can expire, depending on the consent configuration.

Use `hermes gmail disconnect --confirm REVOKE-GOOGLE-ACCESS` to revoke provider access and remove the local connection. `REMOVE-LOCAL-CONNECTION` performs local removal when provider revocation is unavailable. In that case, remove the app from your Google account’s third-party connections. Disconnect revokes local send grants. `hermes privacy delete-owner-data --confirm DELETE-OWNER-DATA` clears local private records while keeping admitted-message identifiers for duplicate prevention. Google-side drafts and uploaded files remain in the mailbox until managed there.

The application connector needs its own Google client and owner consent. Access to Gmail through another connected app does not establish that the HERMES connector is authorized. [Desktop OAuth](https://developers.google.com/identity/protocols/oauth2/native-app) · [Gmail scopes](https://developers.google.com/workspace/gmail/api/auth/scopes) · [Configure consent](https://developers.google.com/workspace/guides/configure-oauth-consent)

## Monitor and reconcile

```powershell
hermes communications inbox --needs-review
hermes communications associate <message-id> --action confirm --application <application-id>
hermes communications lifecycle <application-id>
hermes deadlines list
hermes deadlines reminders
hermes deadlines export C:\private\hermes-deadlines.ics
```

Initial sync uses a bounded recruitment query in the inbox. History sync filters incoming additions and uses headers before fetching relevant content. Fetching uses identifiers and official Gmail methods. A stale checkpoint triggers bounded re-import and deduplication. Rate limits defer sync until its recorded retry time. HERMES keeps short evidence excerpts, attachment metadata, sender and identifiers. It discards unrelated bodies and leaves attachment downloads unused. The owner can request metadata for a stored recruitment thread. [Gmail synchronization](https://developers.google.com/workspace/gmail/api/guides/sync)

Register an owner-reported application with `communications register-application <target.json> --confirm SOURCE-REVIEWED`. The record accepts a HERMES `Job`, an ID, trusted employer mail domains, known references and an optional submitted timestamp. For existing browser applications, the same command can document trusted domains and references against the matching job key. Match results use explicit reference, trusted authenticated sender, role and prior thread evidence. Forwarding, conflicts and weak matches go to review. A browser receipt, an owner-reported application and an email acknowledgement retain distinct source evidence. Recruitment lifecycle events preserve corrections. Mark a known assessment, interview or decision with `communications record`.

Deadlines keep their supporting text. Exact dates and numeric time offsets can be exported. Unresolved abbreviations, naturally ambiguous dates and missing times or zones remain visible for review. The reminders command lists local high-priority actions. ICS export supports manual import and does not schedule an external event.

## Draft, approve and send

Register a contact with `communications register-contact <contact.json> --confirm SOURCE-REVIEWED`. Include `id`, `name`, `employer`, `email`, `source` and `verification`. Use `owner-provided` for known owner-supplied contacts and `public-reviewed` for an exact public source whose address you reviewed. Add `do_not_contact` or use `communications suppress <address>` to prevent outreach.

```powershell
hermes communications draft <application-id> --contact <contact-id> --category recruiter --tone research
hermes communications review <draft-id>
hermes communications approve --manifest <draft-id>=<sha256> --confirm SEND-REVIEWED-MAIL
hermes communications send <draft-id> --grant <grant-id>
hermes communications reconcile <draft-id>
```

Unconnected drafts are local and draft-only. Connect the sending account and prepare a fresh exact manifest when you are ready to authorize a message. Email applications require `--category email-application`, the reviewed instruction, and the same exact `--application-email` as the registered contact. HERMES attaches the role’s approved résumé. Supply separately reviewed cover letters or supporting documents as `--approved-pdf` files. A specified subject line in the application instruction is enforced. `publish-draft` copies only the reviewed draft to Gmail under its own confirmation.

For limited batch sends, supply all exact reviewed manifests and an explicit `--maximum` and `--minutes`. Use `communications revoke <grant-id>` or `hermes stop` to block further admission. Before sending, HERMES verifies the current Google identity and records admission durably. Reconciliation compares the Gmail sent copy to the expected envelope, Message-ID, subject, plain-text body and attachment names and hashes. An ambiguous send stays recorded for inspection and will not be resent automatically. `followups review` recommends a draft only after the configured interval, with a registered recipient and no recent message or incompatible recruitment state. [Gmail sending](https://developers.google.com/workspace/gmail/api/guides/sending)
