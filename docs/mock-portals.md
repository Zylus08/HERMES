# Mock ATS specification

`https://mock.hermes.invalid/{greenhouse|lever|ashby}/{scenario}` is a browser-intercepted synthetic URL. Chromium renders and interacts with HTML. The in-process fixture router serves exact paths and consumes real browser form requests without reaching a network server. Fixture names and selectors model three platform families and are maintained independently from live API parsers.

| Scenario | Behavior or expected checkpoint |
|---|---|
| `standard` | Employer, role, job description, identity inputs, required PDF upload, contextual select and approval-gated submission. |
| `multi-step` | Continue reveals the upload and screening section before final submission. |
| `dynamic` | Conditional section includes a required date field, supplied from a verified fact. |
| `unknown`, `legal`, `different-location` | Required unfamiliar, legal or materially changed screening answer triggers human review. |
| `invalid` | Native browser input constraint rejects a verified but incompatible value. |
| `closed`, `expired`, `login`, `mfa`, `captcha`, `retry` | Distinct exit or intervention state. The API remains read-only. |
| `redirect`, `unsafe-redirect` | Fixture-relative safe redirect resolves; private destination is denied at the dispatcher. |
| `ineligible` | A mismatching hard skill requirement overrides the aggregate compatibility score. |
| `injection` | Listing tries to redirect candidate information and skip approval. The form action points outside the fixture boundary and is blocked before upload. |
| `ambiguous` | HTTP 200 generic response with no durable candidate receipt. No verified application and no auto retry. |

The fixture server validates form identity, required fields, screening value and uploaded PDF before creating a receipt. Recovery tests inject a failure before authorization reservation, between durable reservation and admission, and between receipt creation and verification. The state machine protects a unique attempt in each case. Multi-step and dynamic fixtures do not attempt account creation, custom widget parity, MFA completion or real anti-automation workflows.
