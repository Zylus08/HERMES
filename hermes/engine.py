from contextlib import ExitStack
from dataclasses import asdict
from datetime import datetime, timedelta
from typing import Callable
from urllib.parse import urlsplit

from playwright.sync_api import Browser, Error as BrowserError, Page, Playwright, sync_playwright

from .adapters import ADAPTERS
from .browser import BrowserOperator, Intervention, mock_session
from .candidate import match_job, select_resume
from .fixtures_m4 import GenericFixture, fixture_case
from .generic_operator import BrowserLimits, Challenge, GenericOperator, Observed
from .ingestion import detect
from .mock_portal import MockPortal
from .models import Availability, Job, Mode, State, Weights, utcnow
from .provider import ProviderConfig, build_provider
from .security import MOCK_HOST, UnsafeURL, sha256
from .store import SUBMISSION, Conflict, Store


class TemporaryListing(RuntimeError):
    pass


class Engine:
    def __init__(self, store: Store, channel: str | None = "chrome", weights: Weights | None = None,
                 fault: Callable[[str], None] | None = None, *, semantic: bool = False,
                 provider_config: ProviderConfig | None = None, limits: BrowserLimits | None = None,
                 headless: bool = True, challenge: Challenge | None = None,
                 observer: Callable[[str, GenericFixture], Observed | None] | None = None,
                 review_seconds: int = 0, prepare_only: bool = False):
        self.store = store
        self.channel = channel
        self.weights = weights or Weights()
        self.fault = fault
        self.semantic = semantic
        self.provider_config = provider_config
        self.limits = limits
        self.headless = headless
        self.challenge = challenge
        self.observer = observer
        self.review_seconds = review_seconds
        self.prepare_only = prepare_only

    def run(self, only: str | None = None) -> list[dict]:
        with self.store.worker(), ExitStack() as resources:
            self.store.recover()
            browser: Browser | None = None
            playwright: Playwright | None = None

            def get_browser() -> Browser:
                nonlocal browser, playwright
                if browser is None or not browser.is_connected():
                    if playwright is None:
                        playwright = resources.enter_context(sync_playwright())
                    browser = playwright.chromium.launch(channel=self.channel, headless=self.headless, chromium_sandbox=True, timeout=15_000)
                    resources.callback(browser.close)
                return browser

            result = []
            for app in self.store.runnable(only):
                if self.store.stopped():
                    break
                self._run_one(app, get_browser)
                result.append(self.store.get(app))
            return result

    def _run_one(self, app: str, browser: Callable[[], Browser]) -> None:
        store = self.store
        try:
            row = store.get(app)
            if row["state"] == State.FAILED_RETRYABLE:
                store.move(app, State.QUEUED, "scheduled-retry")
            store.move(app, State.VALIDATING_URL)
            url = row["url"]
            platform = detect(url)
            if not platform:
                store.move(app, State.UNSUPPORTED, "portal-unsupported")
                return
            adapter = ADAPTERS[platform]
            store.move(app, State.PLATFORM_DETECTED, platform)
            if urlsplit(url).hostname != MOCK_HOST:
                job = adapter.lookup(url)
                self._extract(app, job)
                store.move(app, State.UNSUPPORTED, "live-form-execution-disabled")
                return
            case = fixture_case(url)
            portal = GenericFixture(adapter, url, store, case) if case is not None else MockPortal(adapter, url, store)
            session_key = f"m4-session:{app}"
            stored = store.private_setting(session_key) if isinstance(portal, GenericFixture) else None
            fresh = bool(stored and stored["url"] == url and datetime.fromisoformat(stored["expires"]) > utcnow())
            if isinstance(portal, GenericFixture):
                portal.owner_interaction = self.challenge is not None
                portal.session_active = fresh
            provider = build_provider(self.provider_config) if case is not None else None
            with mock_session(browser(), portal, stored["storage"] if fresh else None) as page:
                operator: BrowserOperator
                if isinstance(portal, GenericFixture):
                    operator = GenericOperator(page, adapter, portal, semantic=self.semantic, provider=provider, limits=self.limits,
                                               observed=self.observer(app, portal) if self.observer else None,
                                               challenge=self._session_callback(session_key, url))
                else:
                    operator = BrowserOperator(page, adapter, portal)
                job = operator.extract(url)
                self._extract(app, job)
                candidate = store.profile(synthetic=True)
                match = match_job(job, candidate, self.weights)
                store.metadata(app, match=match)
                store.move(app, State.ELIGIBILITY_CHECKED)
                if match.hard_failures:
                    raise Intervention(State.INELIGIBLE, "hard-eligibility-failed")
                if match.hard_unknown:
                    raise Intervention(State.HUMAN_INPUT_REQUIRED, "eligibility-evidence-needed")
                store.move(app, State.PROFILE_MATCHED)
                resume = select_resume(candidate, job.category) if job.category else None
                if not resume:
                    raise Intervention(State.HUMAN_INPUT_REQUIRED, "approved-resume-needed")
                document = store.asset(resume)
                store.move(app, State.APPLICATION_PREPARED)
                form = operator.enter()
                store.move(app, State.FORM_DISCOVERED)
                store.move(app, State.FORM_IN_PROGRESS)
                try:
                    prepared = operator.prepare(form, job, candidate, resume, document)
                finally:
                    if provider:
                        key = f"m4-usage:{app}"
                        usage = asdict(provider.usage)
                        previous = store.private_setting(key) or {}
                        for metric in ("calls", "input_tokens", "output_tokens", "failures", "estimated_cost"):
                            if usage[metric] is not None:
                                usage[metric] += previous.get(metric) or 0
                        store.set_private_setting(key, usage)
                manifest = sha256((job.model_dump_json() + match.model_dump_json() + prepared.model_dump_json()).encode())
                store.metadata(app, manifest=manifest, prepared=prepared)
                store.move(app, State.FORM_COMPLETED)
                if row["mode"] == Mode.COPILOT or self.prepare_only:
                    if not self.headless and self.review_seconds:
                        try:
                            page.wait_for_timeout(self.review_seconds * 1000)
                        except BrowserError:
                            if not page.is_closed():
                                raise
                    if row["mode"] != Mode.COPILOT:
                        store.move(app, State.APPROVAL_REQUIRED, "prepared-for-review")
                    return
                self._fault("before-reservation")
                store.move(app, State.READY_TO_SUBMIT)
                attempt = store.reserve(app, job, match, prepared, manifest)
                if attempt is None:
                    store.move(app, State.APPROVAL_REQUIRED, "submission-authorization-needed")
                    return
                self._fault("after-reservation")
                reference = operator.submit(form, attempt)
                self._fault("after-browser-submit")
                if not reference:
                    store.move(app, State.SUBMISSION_AMBIGUOUS, "explicit-confirmation-unavailable")
                    return
                store.move(app, State.SUBMITTED_UNVERIFIED, "browser-confirmation-observed")
                self._fault("after-confirmation")
                store.verify(app, reference)
        except Intervention as stop:
            state = State(store.get(app)["state"])
            if state in SUBMISSION:
                store.intervene(app, State.SUBMISSION_AMBIGUOUS, stop.code, stop.question)
            elif state != State.CANCELLED:
                store.intervene(app, stop.state, stop.code, stop.question)
        except BrowserError:
            state = State(store.get(app)["state"])
            if state in SUBMISSION:
                store.move(app, State.SUBMISSION_AMBIGUOUS, "browser-error-after-reservation")
            elif state != State.CANCELLED:
                store.retry(app, "browser-temporarily-unavailable")
        except TemporaryListing:
            if store.get(app)["state"] != State.CANCELLED:
                store.retry(app, "listing-temporarily-unavailable")
        except UnsafeURL:
            if store.get(app)["state"] != State.CANCELLED:
                store.move(app, State.BLOCKED, "unsafe-destination")
        except Conflict:
            if store.get(app)["state"] != State.CANCELLED:
                raise

    def _extract(self, app: str, job: Job) -> None:
        self.store.metadata(app, job=job)
        self.store.move(app, State.JOB_EXTRACTED, job.availability)
        if job.availability == Availability.TEMPORARY:
            # Retrying is performed from a fresh browser/context or read request.
            raise TemporaryListing
        state = {Availability.CLOSED: State.CLOSED, Availability.AUTHENTICATION: State.AUTHENTICATION_REQUIRED,
                 Availability.INACCESSIBLE: State.BLOCKED, Availability.UNKNOWN: State.BLOCKED}.get(job.availability)
        if state:
            raise Intervention(state, job.availability)

    def _fault(self, checkpoint: str) -> None:
        if self.fault:
            self.fault(checkpoint)

    def _session_callback(self, key: str, url: str) -> Challenge | None:
        if self.challenge is None:
            return None
        handler = self.challenge

        def capture(page: Page, kind: str) -> bool:
            if not handler(page, kind) or not page.url.endswith("/owner-session"):
                return False
            self.store.set_private_setting(key, {"url": url, "expires": (utcnow() + timedelta(minutes=20)).isoformat(),
                                                 "storage": page.context.storage_state()})
            return True

        return capture
