# HERMES M4.7 verification

Finalized December 7, 2026. The starting tree was clean at `385406f42a7e38912a54bba922825cf481e53399`, with the M4.6 implementation at `24c93dff1f24b2ec057663113199f2d2f7ceff0f`. The baseline was reproduced with 75 passing tests, covering the existing synthetic engine and static HTTPS contract. The M4.7 implementation commit is `3ab6a74574a32416dffc466c795aba9caf92e669`. [Baseline transcript](m47-baseline-output.txt)

## Independent browser evidence

The separate test application runs an actual HTTP listener on loopback and implements its own multi-document routing, JavaScript-rendered controls, validation, authentication checkpoint, autosave attempt, native multipart parser and receipt output. Playwright drives Chromium through the same guarded bridge used by the operational command. The test alone substitutes a localhost HTTP transport for the installed pinned HTTPS transport.

The server independently checks the values and PDF bytes received from the browser. The operator prepared a local manifest, rejected unauthorized native submission, performed one approved POST, and persisted the job-bound receipt. The test suite also covers a mixed batch with an L3 receipt, an L2 local fill, a local handoff, a closed opening, and an unknown required control. Expected catches include foreign action, a redirect, an overriding submit button, packet/body drift, session expiry, and restart after an ambiguous or interrupted submission. [Independent service](../tests/m47_portal.py) · [Browser assertions](../tests/test_m47.py)

## Public websites and provider

Only public listing data was requested from Greenhouse, Lever and Ashby. The new CLI verified the intake and local checklist path on a real public Greenhouse posting using an empty profile. Google Forms and generic employer sites have separately documented current scope and manual fallback. These observations do not establish browser-write permission for any real tenant. [Public feed results](m47-public-ats-output.txt) · [CLI intake result](m47-cli-public-output.json) · [Live capability matrix](../docs/m47-platform-matrix.md)

The official OpenAI diagnostic sent one fictional field hint and returned HTTP 401, without structured output or token usage. The Groq and Gemini provider configuration and official-origin guards are implemented. A usable Groq/Gemini credential or configured Ollama model was not available for a successful inference test. [Provider diagnostic](m47-provider-diagnostic.json) · [Credential presence and local runtime checks](m47-provider-environment.json)

## Result boundaries

The offline browser operator and the independent HTTP service establish the local workflow. The authorized static M4.6 transport remains separate. Genuine browser preparation, genuine browser submission, and independent genuine confirmation remain blocked pending a consenting tenant workflow and separate owner consent. For login outside the supported same-origin owner navigation, use the manual handoff rather than importing personal browser cookies or automating access controls.

The final Gravitas regression passed **86 of 86 tests in 246.66 seconds**, including all 75 baseline tests and 11 M4.7 cases. The independent submission test ran with `HERMES_M47_SHOW_FIXTURE=1`, exercising the visible Chromium path. Mypy reported zero issues across 33 files, and compilation passed. The acceptance matrix records 16 PASS and four BLOCKED gates.

- [Final regression transcript](m47-regression-output.txt)
- [Static verification](m47-static-output.txt)
- [M4.7 acceptance matrix](acceptance.json)
- [Owner quick start and exact prerequisites](../docs/m47-owner-guide.md)
- [Browser architecture and data transfer controls](../docs/m47-browser-architecture.md)
- [Security review](../docs/m47-security.md)

## Reproduce

```powershell
.\.venv\Scripts\python.exe -m pytest -vv --tb=short
.\.venv\Scripts\python.exe -m mypy hermes scripts
.\.venv\Scripts\python.exe -m compileall -q hermes tests scripts
.\.venv\Scripts\python.exe scripts\smoke_live.py
```

To exercise the visible Chromium branch of the independent applicant test, assign `HERMES_M47_SHOW_FIXTURE=1` in the test environment and run `tests/test_m47.py::test_independent_dynamic_browser_submission`. The default test path is headless. In the managed terminal, Chromium and loopback verification used the local process authorization path and left Chromium’s sandbox enabled.
