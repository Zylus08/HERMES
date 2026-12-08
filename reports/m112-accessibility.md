# Critical workflow accessibility

The production bundle was checked in Windows Chrome at 1440 × 900 and 390 × 844. Prior genuine-production-bundle checks at 1440 × 960 were retained. Verification used Playwright role/name queries, focus and keyboard assertions, computed styles, and targeted checks of browser behavior. [Final browser transcript](m112-focused-final.txt) · [Earlier bundle checks](../tests/test_m11_browser.py)

| Requirement | Observed result |
|---|---|
| Keyboard navigation | Keyboard can open global search, enter the named search field, activate settings controls and navigate the mobile menu. |
| Visible focus | Keyboard focus on the emergency stop launcher resolves a solid 2 px outline. Earlier browser tests also check keyboard search focus. [Focus screenshot](m112-browser/nexus-m112-keyboard-focus.png) |
| Modal focus containment and restoration | The native modal focuses **Close dialog** for critical confirmation. Tab stays inside the modal or browser chrome. Escape closes it and restores focus to its invoker. Unique label IDs associate each modal with its title. |
| Accessible input names | Production Playwright role/label queries cover the candidate upload, role choice, browser permission JSON, reviewed recipient, deadline evidence, auth checkpoint and command palette. |
| Error association | Malformed permission JSON sets `aria-invalid`, links the explicit error through `aria-describedby`, and announces it in an alert. The replaced-session warning is announced and private workspace controls are removed. |
| Status announcements | Tests inspect the real action progress status and named local task progress bar. Loading, interruption and failed authorization display their own state. [Interrupted task](m112-browser/nexus-m112-interrupted-admission.png) |
| Critical confirmation | Opening stop and closing with Escape leaves the stop state unchanged. Explicit **Confirm** activates it. Exact external application dialogs separately show the reviewed digest, with a backend refusal on drift. |
| Essential contrast | The emergency stop, its confirm control and the primary intake control met the measured 4.5:1 text contrast threshold. |
| Desktop and mobile navigation | Desktop primary navigation remains named. The 390 px mobile toggle exposes expanded/collapsed state and its Escape path. [Mobile screenshot](m112-browser/nexus-m112-mobile-navigation.png) |
| External action from shortcuts | Ctrl+K inside a critical modal leaves a single dialog open and does not change stop or send state. Escape or opening the normal search palette never confirms a write. The counted ATS tests require explicit confirmation. |

This covers essential supported controls with targeted browser assertions. Assistive-technology sessions with a dedicated screen reader, full-page WCAG conformance, and all themes or browser combinations remain unverified.
