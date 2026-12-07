"""Actual bundled browser coverage for empty, sensitive and uncertain local states."""

import re
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from playwright.sync_api import expect, sync_playwright

from hermes.applicant_browser import NativeOperator
from hermes.applicant_workflow import intake
from hermes.axon import SourceInput
from hermes.gmail import Gmail
from hermes.liaison import SendState
from hermes.models import Availability, Job, Role, State
from hermes.nexus_services import NexusServices
from hermes.perception import Control
from hermes.screening import observe
from hermes.store import Conflict, Store
from m47_portal import Portal
from m7_api import MailAPI
from test_m10 import server, shot
from test_m47 import DOCUMENT, approved, ledger
from test_m7 import connect_test, owner


def contrast(color, background):
    def luminance(value):
        channels = [int(part) / 255 for part in re.findall(r"\d+", value)[:3]]
        linear = [entry / 12.92 if entry <= .04045 else ((entry + .055) / 1.055) ** 2.4 for entry in channels]
        return sum(weight * entry for weight, entry in zip((.2126, .7152, .0722), linear))

    low, high = sorted((luminance(color), luminance(background)))
    return (high + .05) / (low + .05)


def test_entry_states_and_sensitive_intervention_in_production_browser(tmp_path):
    service = NexusServices(Store(tmp_path / "browser-audit.sqlite3"))
    sensitive = "Please provide your work authorization and immigration status"
    keywords = "Fictional ambiguous employer opening"
    with server(service) as (site, token), sync_playwright() as browser:
        chrome = browser.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        page = chrome.new_page(viewport={"width": 1440, "height": 960})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(site + "/#open=" + token)
        expect(page.get_by_role("heading", name="Mission Control", exact=True)).to_be_visible()
        expect(page.get_by_text("No applications in this view.", exact=False)).to_be_visible()
        primary = page.get_by_role("button", name="New intake")
        colors = primary.evaluate("(element) => [getComputedStyle(element).color, getComputedStyle(element).backgroundColor]")
        assert contrast(*colors) >= 4.5
        shot(page, "aegis-empty")
        page.keyboard.press("Control+k")
        expect(page.get_by_role("dialog", name="Search HERMES")).to_be_visible()
        expect(page.locator("#global-query")).to_be_focused()
        page.keyboard.press("Escape")
        expect(page.get_by_role("dialog")).to_have_count(0)

        job = Job(platform="tenant-static", key="aegis-screen", url="https://example.com/controlled",
                  employer="Fictional Aegis", role="Engineer", category=Role.SOFTWARE, availability=Availability.ACTIVE)
        field = Control(id="eligibility", name="eligibility", label=sensitive, kind="text", context="Owner decision",
                        required=True, visible=True, enabled=True, locator_strategy="review")
        observe(service.store, "fictional-app", job, field)
        service.axon.stage(SourceInput(text=f"Role: {keywords}\nVerify the employer with the owner."))
        page.get_by_role("navigation").get_by_role("link", name="Interventions").click()
        expect(page.get_by_role("heading", name="Review inbox")).to_be_visible()
        page.locator("li").filter(has_text=sensitive).get_by_role("button", name="Review", exact=True).click()
        expect(page.get_by_role("dialog", name="Review screening question")).to_be_visible()
        expect(page.get_by_label("Reviewed answer")).to_have_count(0)
        expect(page.get_by_label("Decision").locator("option")).to_have_count(1)
        shot(page, "aegis-sensitive")
        page.get_by_role("button", name="Record scoped decision").click()
        expect(page.get_by_role("dialog", name="Review screening question")).to_have_count(0)
        expect(page.get_by_text(sensitive, exact=True)).to_have_count(0)
        row = page.locator("li").filter(has_text=keywords)
        row.get_by_role("button", name="Defer 24h").click()
        expect(row).to_have_count(0)
        page.reload()
        expect(page.get_by_role("heading", name="Review inbox")).to_be_visible()
        expect(page.get_by_text("No unresolved interventions in this view.")).to_be_visible()
        page.set_viewport_size({"width": 390, "height": 844})
        page.get_by_role("button", name="Toggle navigation").click()
        page.get_by_role("navigation").get_by_role("link", name="System Health").click()
        expect(page.get_by_role("heading", name="Service status")).to_be_visible()
        expect(page.get_by_text("Task worker")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        shot(page, "aegis-mobile-health")
        assert not errors
        chrome.close()


def test_concurrent_browser_confirmations_admit_once(ledger):
    permission = approved("standard")
    ledger.register(permission)
    application = intake(ledger, [permission.posting_url])["applications"][0]["id"]
    with Portal(DOCUMENT) as portal:
        operation = NativeOperator(ledger, transport=portal.transport, visible=False)
        [review] = operation.work(app=application)
        ledger.approve(application, review["digest"], submit=True)
        gate = Barrier(2, timeout=5)

        def submit(_):
            gate.wait()
            try:
                return operation.work(app=application, stage="submit")
            except Conflict:
                return []

        with ThreadPoolExecutor(2) as pool:
            list(pool.map(submit, range(2)))
        assert ledger.get(application)["state"] == State.SUBMISSION_VERIFIED
        assert [path for path, _ in portal.writes] == ["/standard/send"]


def test_concurrent_mail_confirmations_admit_once(owner):
    store, liaison = owner
    with MailAPI() as mail:
        connect_test(store, mail, "read", "send")
        gmail = Gmail(store, transport=mail.transport)
        draft = liaison.prepare("app-one", "recruiter", "recruiter")
        identity = draft["manifest"]["id"]
        grant = liaison.approve(gmail, {identity: draft["digest"]})
        gate = Barrier(2, timeout=5)

        def submit(_):
            gate.wait()
            try:
                return liaison.send(gmail, identity, grant)
            except Conflict:
                return None

        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(submit, range(2)))
        assert sum(row is not None and row["state"] == SendState.SENT_VERIFIED for row in outcomes) == 1
        assert mail.writes == ["messages/send"]
