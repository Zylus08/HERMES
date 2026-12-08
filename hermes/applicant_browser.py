"""Browser-native applicant workflow over the guarded HTTP bridge."""

import json
import re
from collections.abc import Callable
from contextvars import copy_context
from time import monotonic
from typing import cast
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import Browser, Error as BrowserError, Locator, Page, StorageState, sync_playwright

from .applicant_ledger import ApplicantLedger, EXECUTION_BLOCKED
from .applicant_network import BrowserBridge, BrowserTransport, pinned_browser_transport
from .applicant_policy import BrowserBlocked, BrowserIntervention, BrowserManifest, BrowserPermission, FieldPlan
from .browser import Intervention
from .candidate import select_resume
from .classification import Resolver
from .complex_forms import sections
from .generic_operator import apply_action, plan
from .models import Availability, Job, State
from .perception import Control, SAFE_NAME, discover, state_key, visible_errors
from .provider import ProviderConfig, build_provider
from .privacy import redact
from .resolver import official, sanitize
from .security import sha256
from .screening import observe
from .task_diagnostics import mark


NEXT = re.compile(r"^(Apply|Start application|Continue|Continue to application|Continue to review|Next|Review application)$", re.I)
AUTH = re.compile(r"^(Sign in|Log in|Complete fixture sign-in|Continue sign-in|Continue authentication)$", re.I)
OwnerAction = Callable[[Page], bool]
Checkpoint = Callable[[str, str, str], None]


def _stable(field: Control) -> dict:
    return field.model_dump(mode="json", exclude={"visible", "enabled", "current", "error"})


def _shape(form: Locator, page: Page, permission: BrowserPermission) -> str:
    target = urljoin(page.url, form.get_attribute("action") or page.url)
    if (sanitize(target) != target or "https://" + (urlsplit(target).hostname or "") != permission.origin
            or form.get_attribute("method", timeout=3000) != "post" or form.get_attribute("enctype") != "multipart/form-data"
            or form.get_attribute("target") not in (None, "_self") or form.get_attribute("novalidate") is not None):
        raise BrowserBlocked("The observed native form would use an unsupported transfer or origin")
    return target


def _hidden(form: Locator) -> tuple[tuple[str, str], ...]:
    secret: dict[str, str] = {}
    for field in form.locator('input[type="hidden"]:not([disabled])').all():
        name, value = field.get_attribute("name") or "", field.get_attribute("value") or ""
        if not SAFE_NAME.fullmatch(name) or name in secret or len(value) > 512 or any(ord(char) < 32 for char in value):
            raise BrowserIntervention("A hidden form control has an unsupported shape")
        secret[name] = value
    return tuple(secret.items())


def _submit_control(form: Locator, *, ready: bool = True) -> Locator:
    controls = form.locator('button[type="submit"],input[type="submit"]').all()
    if (len(controls) != 1 or ready and (not controls[0].is_visible() or not controls[0].is_enabled())
            or any(controls[0].get_attribute(name) is not None for name in
                   ("name", "formaction", "formmethod", "formtarget", "formenctype", "formnovalidate"))):
        raise BrowserBlocked("The page does not expose one eligible native submit button")
    return controls[0]


def _active_step(form: Locator) -> str:
    visible = form.locator("[data-application-step]:visible")
    if visible.count() != 1:
        raise BrowserIntervention("Application must expose a single active section")
    return visible.get_attribute("data-application-step") or ""


def _stages(form: Locator) -> tuple[str, ...]:
    stages = tuple(node.get_attribute("data-application-step") or "" for node in form.locator("[data-application-step]").all())
    if stages and (len(stages) > 10 or len(set(stages)) != len(stages) or stages[-1] != "review"
                   or any(not re.fullmatch(r"[a-z][a-z0-9-]{0,39}", stage) for stage in stages) or _active_step(form) != stages[0]):
        raise BrowserIntervention("Application sections need owner review before stepping through this form")
    return stages


def _applicant_form(page: Page, permission: BrowserPermission, bridge: BrowserBridge, owner: OwnerAction | None,
                    checkpoint: Checkpoint) -> Locator:
    checkpoint("entry", "inspect-reviewed-pages", "inspect")
    page.goto(permission.entry_url, wait_until="domcontentloaded")
    visited: set[str] = set()
    for _ in range(6):
        if page.url in visited or page.url not in permission.approved_reads or len(page.frames) != 1:
            raise BrowserIntervention("Unexpected page transition or frame. Continue by manual handoff")
        visited.add(page.url)
        marker = page.locator("[data-owner-checkpoint]:visible")
        owner_stage = marker.get_attribute("data-owner-checkpoint") if marker.count() == 1 else None
        if owner_stage in {"account-creation", "email-verification", "session-expired"}:
            checkpoint(owner_stage, "complete-in-owner-browser", "owner-intervention")
            raise BrowserIntervention(f"{owner_stage.replace('-', ' ').capitalize()} required. Resume inspection after completing the owner handoff")
        login = page.get_by_role("link", name=AUTH)
        password_control = page.locator('input[type="password"]').count()
        if login.count() or password_control or page.locator('[data-challenge], input[autocomplete="one-time-code"]').count():
            checkpoint("authentication", "complete-reviewed-owner-sign-in", "owner-intervention")
            permitted = login.count() == 1 and urljoin(page.url, login.get_attribute("href") or "") in permission.auth_reads
            if not owner or not permitted or "auth" not in permission.operations or password_control:
                raise BrowserIntervention("Authentication required. Use the owner checkpoint for an approved link or complete it in manual handoff")
            bridge.owner_auth = True
            try:
                if not owner(page):
                    raise BrowserIntervention("Owner authentication did not finish")
                page.wait_for_load_state("domcontentloaded")
            finally:
                bridge.owner_auth = False
            continue
        form = page.locator("form:visible")
        if form.count() == 1 and form.locator('button[type="submit"],input[type="submit"]').count():
            return form
        if form.count() and form.locator("input:visible,textarea:visible,select:visible").count():
            checkpoint("intermediate-transfer", "complete-in-owner-browser", "separate-transfer-authorization")
            raise BrowserIntervention("An intermediate application form needs a separate approved workflow")
        choices = [link for link in page.get_by_role("link", name=NEXT).all() if link.is_visible()]
        if len(choices) != 1 or urljoin(page.url, choices[0].get_attribute("href") or "") not in permission.approved_reads:
            raise BrowserIntervention("No unique approved applicant step was found")
        next_url = urljoin(page.url, choices[0].get_attribute("href") or "")
        if next_url in permission.auth_reads:
            raise BrowserIntervention("Authentication requires an explicit owner checkpoint")
        page.goto(next_url, wait_until="domcontentloaded")
    raise BrowserIntervention("Applicant navigation limit reached")


class NativeOperator:
    def __init__(self, ledger: ApplicantLedger, *, transport: BrowserTransport = pinned_browser_transport,
                 owner: OwnerAction | None = None, visible: bool = True, hold: int = 0, channel: str | None = "chrome",
                 provider: ProviderConfig | None = None, fault: Callable[[str], None] | None = None):
        self.ledger, self.transport, self.owner, self.visible, self.hold = ledger, transport, owner, visible, hold
        self.channel, self.provider, self.fault = channel, provider, fault

    def _checkpoint(self, when: str) -> None:
        if self.fault:
            self.fault(when)

    def work(self, *, batch: str | None = None, app: str | None = None, stage: str = "inspect",
             expected_digest: str | None = None) -> list[dict]:
        if stage not in {"inspect", "fill", "submit"}:
            raise ValueError("Unknown browser stage")
        with self.ledger.store.worker():
            self.ledger.recover()
            rows = self.ledger.rows(batch, app)
            if not rows:
                raise BrowserBlocked("Choose an existing applicant batch or ID")
            active = [row for row in rows if row["permission"] and row["state"] not in EXECUTION_BLOCKED and row["reason"] != "owner-paused"]
            if active and not self.ledger.store.stopped():
                with sync_playwright() as playwright:
                    browser: Browser | None = None
                    try:
                        for row in active:
                            if self.ledger.store.stopped():
                                break
                            if browser is None or not browser.is_connected():
                                browser = playwright.chromium.launch(channel=self.channel, headless=not self.visible, chromium_sandbox=True,
                                                                       timeout=15000, args=["--disable-quic", "--dns-prefetch-disable",
                                                                           "--host-resolver-rules=MAP * ~NOTFOUND",
                                                                           "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"])
                            self._one(browser, row["id"], stage, expected_digest=expected_digest)
                    finally:
                        if browser and browser.is_connected():
                            browser.close()
            return [self.ledger.report(row["id"]) for row in rows]

    def _one(self, browser: Browser, app: str, stage: str, *, expected_digest: str | None = None) -> None:
        bridge = None

        def checkpoint(name: str, next_action: str, requires: str) -> None:
            mark(browser=name if name in {"manifest-review", "review", "submit", "confirmation"} else "form-section")
            self.ledger.checkpoint(app, name, next_action, requires=requires)

        try:
            mark(browser="opening-reviewed-form", admission="not-observed", confirmation="not-observed")
            permission = self.ledger.permission(app)
            permission.check({"inspect": "inspect", "fill": "fill", "submit": "submit"}[stage])
            bridge = BrowserBridge(permission, self.transport, self.ledger.store.stopped)
            storage = self.ledger.session(app, permission) if "session" in permission.operations else None
            context = browser.new_context(offline=True, service_workers="block", accept_downloads=False,
                                          permissions=[], storage_state=cast(StorageState | None, storage))
            context.set_default_timeout(3500)
            context.set_default_navigation_timeout(6500)
            try:
                context.route_web_socket("**/*", lambda socket: socket.close())
                page = context.new_page()
                bridge.page = page
                operation_context = copy_context()
                context.route("**/*", lambda route: operation_context.copy().run(bridge.route, route))
                form = _applicant_form(page, permission, bridge, self.owner, checkpoint)
                if "session" in permission.operations:
                    self._save_session(app, permission, page, bridge)
                served = bridge.cache.get(page.url)
                if not served:
                    raise BrowserIntervention("Application page provenance could not be captured")
                session = bridge.validated_cookies()
                manifest, document = self._observe(app, page, form, permission, sha256(served.body), session)
                previous = self.ledger.get(app)["digest"]
                self.ledger.save(app, manifest)
                checkpoint("manifest-review", "resolve-missing-fields" if manifest.unresolved else "review-current-manifest", "owner-approval")
                if (stage == "inspect" or previous != manifest.digest()
                        or expected_digest is not None and expected_digest != manifest.digest()
                        or stage == "submit" and manifest.unresolved):
                    self._hold(page)
                    return
                self.ledger.confirm_fill(app, manifest, submit=stage == "submit")
                bridge.freeze(session)
                self._fill(form, manifest, document, lambda: self.ledger.confirm_fill(app, manifest, submit=stage == "submit"), checkpoint)
                if stage == "fill":
                    state = State.HUMAN_INPUT_REQUIRED if manifest.unresolved else State.FORM_COMPLETED
                    self.ledger.report_state(app, state, "browser-filled-in-isolated-review-session")
                    self._hold(page)
                    return
                if manifest.unresolved or _shape(form, page, permission) != manifest.destination or _hidden(form) != manifest.hidden:
                    raise BrowserIntervention("Browser contents changed or still require human review")
                button = _submit_control(form)
                checkpoint("submit", "check-destination-receipt", "exact-submit-approval")
                self._checkpoint("before-native-submit")
                bridge.arm = (manifest, lambda: self.ledger.admit(app, manifest))
                with page.expect_response(lambda response: response.request.method == "POST" and response.url == manifest.destination, timeout=5000):
                    button.click()
                bridge.arm = None
                self._checkpoint("after-native-submit")
                self._finish(app, permission, manifest, page, bridge)
                checkpoint("confirmation", "review-recorded-outcome", "none")
            finally:
                context.close()
        except (BrowserError, BrowserBlocked, Intervention, ValueError) as error:
            if bridge and bridge.attempt:
                self.ledger.finish(app, bridge.attempt, None, ambiguous=True)
            else:
                if isinstance(error, BrowserIntervention) and str(error).startswith("Session expired"):
                    self.ledger.revoke_session(app)
                reason = bridge.error if bridge and bridge.error else str(error)
                state = State.HUMAN_INPUT_REQUIRED if isinstance(error, (BrowserIntervention, Intervention)) else State.APPROVAL_REQUIRED if isinstance(error, BrowserBlocked) and "owner approval" in str(error) else State.BLOCKED
                self.ledger.report_state(app, state, reason if not isinstance(error, BrowserError) or (bridge and bridge.error) else "browser-closed-or-navigation-blocked")

    def _save_session(self, app: str, permission: BrowserPermission, page: Page, bridge: BrowserBridge) -> None:
        valid = {entry.split("=", 1)[0] for entry in bridge.validated_cookies().split("; ") if entry}
        cookies = [cookie for cookie in page.context.cookies(permission.entry_url) if cookie["name"] in valid
                   and cookie["domain"] == urlsplit(permission.entry_url).hostname and cookie["secure"] and cookie["httpOnly"]]
        if cookies:
            self.ledger.save_session(app, permission, {"cookies": cookies, "origins": []})

    def _hold(self, page: Page) -> None:
        if not self.visible or not self.hold:
            return
        deadline = monotonic() + self.hold
        while not page.is_closed() and not self.ledger.store.stopped() and monotonic() < deadline:
            page.wait_for_timeout(200)

    def _observe(self, app: str, page: Page, form: Locator, permission: BrowserPermission, document_digest: str,
                 session: str) -> tuple[BrowserManifest, bytes]:
        target = _shape(form, page, permission)
        stages = _stages(form)
        _submit_control(form, ready=not stages)
        official_job = official(page.url)
        if (official_job is None or official_job[1] != permission.key) and page.locator(f'[data-job-id="{permission.job_id}"]').count() != 1:
            raise BrowserIntervention("Applicant page job identity does not match the reviewed permission")
        profile = self.ledger.store.profile()
        if profile.synthetic or not profile.revision:
            raise BrowserIntervention("Verify an owner profile before browser preparation")
        title = page.get_by_role("heading", level=1).first.inner_text().strip()[:160]
        job = Job(platform="tenant-static", key=permission.key, url=permission.posting_url, employer=permission.employer,
                  role=title, category=permission.role, availability=Availability.UNKNOWN, apply_url=permission.entry_url)
        backend = build_provider(self.provider)
        resolver = Resolver(profile, job, semantic=backend is not None, provider=backend)
        resume = select_resume(profile, permission.role)
        observed = discover(form, page.url, hidden_options=bool(stages))
        planned, unresolved = [], []
        for field in observed:
            resolution = resolver.resolve(field)
            action = plan(field, resolution)
            if action is None or field.locator_strategy != "form-control-name" or action.action == "upload" and resume is None:
                if field.required or field.current or field.sensitivity == "review" or not field.enabled:
                    unresolved.append(field.label or field.name or "Unidentified control")
                    if field.kind != "file" and field.label:
                        observe(self.ledger.store, app, job, field)
                continue
            if not field.enabled and field.visible:
                unresolved.append(field.label or field.name)
                continue
            planned.append(FieldPlan(field=field.model_copy(update={"current": (), "error": ""}), action=action, answer=resolution.answer))
        fields = {item.field.name for item in planned}
        hidden = _hidden(form)
        if fields & {name for name, _ in hidden}:
            raise BrowserIntervention("Overlapping hidden and visible applicant fields")
        public_text = page.locator("body").inner_text()[:25000]
        signature = sha256(json.dumps([permission.key, page.url, target, document_digest, sha256(session.encode()) if session else "",
                                      public_text, [field.review_record() for field in observed]],
                                      sort_keys=True).encode())
        document = self.ledger.store.asset(resume) if resume and any(item.action.action == "upload" for item in planned) else b""
        manifest = BrowserManifest(permission=permission.id, permission_digest=permission.digest(), key=permission.key,
                                   page_url=page.url, destination=target, revision=profile.revision,
                                   resume_id=resume.id if document and resume else None, resume_sha256=sha256(document) if document else None,
                                   fields=tuple(planned), hidden=hidden, unresolved=tuple(unresolved), form_digest=signature,
                                   review_text=redact(public_text), session_bound=bool(session), stages=stages,
                                   association=self.ledger.source_association(app),
                                   sections=sections(observed, {field.field.id for field in planned}) if stages else ())
        return manifest, document

    def _fill(self, form: Locator, manifest: BrowserManifest, document: bytes, check: Callable[[], None], checkpoint: Checkpoint) -> None:
        known = {item.field.id: item for item in manifest.fields}
        seen: set[str] = set()
        deadline = monotonic() + 25
        step = 0
        for _ in range(10 + 3 * len(manifest.stages)):
            if monotonic() >= deadline or self.ledger.store.stopped():
                raise BrowserBlocked("Browser fill stopped or timed out")
            fields = discover(form, manifest.page_url, hidden_options=bool(manifest.stages))
            active = _active_step(form) if manifest.stages else "application"
            if manifest.stages and active != manifest.stages[step]:
                raise BrowserIntervention("Unexpected application section. Review this step manually")
            signature = state_key(fields, step)
            if signature in seen:
                raise BrowserIntervention("Repeated browser form state needs review")
            seen.add(signature)
            changed = False
            for field in fields:
                if not field.visible or not field.enabled:
                    continue
                item = known.get(field.id)
                if item is None:
                    if field.current or field.required and (field.label or field.name or "Unidentified control") not in manifest.unresolved:
                        raise BrowserIntervention("A new mandatory or prefilled browser control needs approval")
                    continue
                if _stable(field) != _stable(item.field):
                    raise BrowserIntervention("An approved browser control changed after navigation")
                if field.current != item.action.values:
                    check()
                    apply_action(form, field, item.action, document)
                    changed = True
            if not changed:
                if visible_errors(form) or any(item.error for item in fields if item.visible and item.id in known):
                    raise BrowserIntervention("Browser validation reports a field needing review")
                if not manifest.stages or active == "review":
                    checkpoint("review", "verify-prepared-fields", "exact-manifest")
                    return
                if any(field.visible and field.id not in known and (field.required or field.sensitivity == "review") for field in fields):
                    checkpoint(active, "complete-unresolved-fields", "owner-intervention")
                    raise BrowserIntervention("This application section requires owner review")
                panel = form.locator(f'[data-application-step="{active}"]')
                next_button = panel.get_by_role("button", name=NEXT, exact=True)
                if (next_button.count() != 1 or next_button.get_attribute("type") != "button"
                        or not next_button.is_enabled() or any(next_button.get_attribute(name) is not None for name in ("formaction", "form", "formmethod"))):
                    checkpoint(active, "complete-in-owner-browser", "separate-transfer-authorization")
                    raise BrowserIntervention("The next section requires a separate reviewed action")
                checkpoint(active, "advance-in-isolated-browser", "exact-manifest")
                check()
                next_button.click()
                step += 1
                if form.page.url != manifest.page_url:
                    raise BrowserIntervention("A section tried to leave the reviewed application page")
        raise BrowserIntervention("Browser action limit reached")

    def _finish(self, app: str, permission: BrowserPermission, manifest: BrowserManifest, page: Page, bridge: BrowserBridge) -> None:
        if not bridge.attempt:
            raise BrowserBlocked(bridge.error or "The browser never admitted a native submission")
        if not bridge.result:
            self.ledger.finish(app, bridge.attempt, None, ambiguous=True)
            return
        response = bridge.result
        reference = None
        if page.url == manifest.destination and response.status in {200, 201}:
            locator = page.locator(f'output[id="{permission.receipt_id}"][data-job-id="{permission.job_id}"]')
            if locator.count() == 1 and locator.is_visible():
                value = locator.inner_text().strip()
                if re.fullmatch(re.escape(permission.receipt_prefix) + r"[A-Z0-9]{8,40}", value):
                    reference = value
        self.ledger.finish(app, bridge.attempt, {"reference": reference, "key": permission.key, "destination": manifest.destination,
                                                "http_status": response.status, "response_sha256": sha256(response.body)},
                           ambiguous=response.status >= 500 or 300 <= response.status < 400)
