# AXON universal intake

AXON stages source evidence in the existing local SQLite database. Original request text or document bytes and each parsed proposal are encrypted under the Windows account that runs HERMES. Each source records its content digest, capture time, provenance and optional source URL. Each opportunity records evidence offsets into the stored text and, for Windows OCR, the corresponding line and word boxes.

Text and structured records enter the same extraction and review pipeline. Separate role sections carry only their own criteria. An employer header can apply to subsequent role sections until the next employer header. Ambiguous links require the owner to pick an observed application destination. Application links are validated on review, and recognized ATS identities deduplicate across tracked URLs and prior application records. Unknown destinations remain manual handoffs. The resolver uses bounded credentialless HTTPS with public-address validation for every hop and refuses social destinations. Existing applicant permissions and exact manifests still govern browser transfers and submissions.

Use `hermes axon stage` for URLs or text, `--clipboard` for the current clipboard and `--file` for PDF, CSV, JSON, TXT, Markdown, PNG or JPEG. A screenshot can also accept a manual transcription in the text argument. Review with `hermes axon source <id>`. Commit a JSON array of selected opportunity IDs with optional employer, role, route and observed link corrections using `hermes axon commit <review.json>`. Source previews never fetch links or transfer applicant data. A reviewed commit may perform public read-only link lookups. Opportunity drafts remain local until an independent communication action is authorized.

## Social platform capabilities

| Capability | LinkedIn | X |
| --- | --- | --- |
| Owner supplies source URL, text, screenshot or export | Supported | Supported |
| Owner explicitly captures the open post or visible link | Supported | Supported |
| Authorized public post retrieval | Member post reads require approved application access | Optional app-only single-post lookup through the official X API |
| Saved posts, private account data, automated DMs | Owner browsing and manual handoff | Owner browsing and manual handoff |
| Published application email | Exact recipient and explicit source instruction enter the separate M7 draft-and-approval flow | Same |
| Alternative openings | Existing HUNTER employer registry and official public feeds | Same |

LinkedIn developer products require separate permission for member content. This workspace has no authorized LinkedIn member-read, saved-post, or message integration. X lookup is opt-in with `HERMES_X_BEARER_TOKEN` inside the HERMES process environment and an entitled X application. The credential is used only with the fixed official X API host. Use `hermes axon x-post <url>` for a single public post. Genuine social access requires owner credentials and provider entitlement. [LinkedIn permissions](https://learn.microsoft.com/en-us/linkedin/shared/authentication/getting-access) · [LinkedIn Posts API](https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/posts-api?view=li-lms-2026-04) · [X single post lookup](https://docs.x.com/x-api/posts/get-post-by-id) · [X app-only authentication](https://docs.x.com/fundamentals/authentication/oauth-2-0/application-only).

## Chromium capture

1. Open `chrome://extensions` or `edge://extensions`. Enable Developer mode and load the repository’s `extension` folder unpacked.
2. Start Mission Control on 127.0.0.1:8765 or run `hermes axon serve-capture` on the same port. Issue a short-lived token in Settings or via `hermes axon pair`.
3. On the recruitment page, open the extension. Capture the current URL alone, inspect the current selection or inspect the visible article. Review the text and tick the links to transfer. Select **Stage capture**.
4. Open Universal Intake to review the result. Revoke or replace the pairing in Settings or via `hermes axon revoke`. The extension token is scoped to capture and kept only in the current browser session.

The extension uses `activeTab`, `scripting`, and ephemeral `storage`. Its host permission is limited to the loopback host. The server requires the exact unpacked extension origin and expiring pairing token for capture. [Chrome activeTab](https://developer.chrome.com/docs/extensions/develop/concepts/activeTab) · [Chrome extension network requests](https://developer.chrome.com/docs/extensions/develop/concepts/network-requests).

## Screenshot availability

PNG and JPEG decoding is limited by byte count, dimensions, frame count and decoded pixel count. Windows OCR requires an installed OCR language. Transcription remains available for lower-quality or unsupported images. HERMES records whether text came from the Windows OCR engine or the owner. [Windows OCR](https://learn.microsoft.com/en-us/uwp/api/windows.media.ocr.ocrengine?view=winrt-19041).
