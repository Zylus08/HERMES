"""Focused closure checks against the real production bundle and independent services."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event

from playwright.sync_api import TimeoutError as BrowserTimeout, expect, sync_playwright

import pytest

from hermes.applicant_browser import NativeOperator
from hermes.applicant_workflow import intake
from hermes.axon import SourceInput
from hermes.axon_capture import PAIRING
from hermes.gmail import Gmail, configured, connect, disconnect
from hermes.hunter import Hunter
from hermes.models import State, utcnow
from hermes.nexus_services import NexusServices
from hermes.store import Store
from m47_portal import Portal
from m7_api import MailAPI, message
from test_m10 import server, shot
from test_m47 import DOCUMENT, approved, ledger  # pytest fixture imported here
from test_m7 import OAUTH, connect_test, owner  # pytest fixture imported here
from test_m8 import api_response, enterprise, greenhouse
from test_m111_workflows import inbox


def choose(page, name):
    return page.get_by_role("button", name=name, exact=True)


def review_application(page, identity):
    page.evaluate("(id) => { location.hash = 'applications/' + id; }", identity)
    expect(page.get_by_role("heading", name="Application review", exact=True)).to_be_visible()


def approve_submission(page):
    choose(page, "Review submission approval").click()
    dialog = page.get_by_role("dialog", name="Authorize external submission")
    expect(dialog.get_by_text("Reviewed digest")).to_be_visible()
    dialog.get_by_role("button", name="Approve exact submit").click()
    expect(choose(page, "Submit externally")).to_be_visible()


def contrast(button):
    return button.evaluate(r"""element => {
      const style = getComputedStyle(element);
      const luminance = color => color.match(/\d+/g).slice(0, 3).map(Number).map(value => {
        const channel = value / 255;
        return channel <= .04045 ? channel / 12.92 : ((channel + .055) / 1.055) ** 2.4;
      }).reduce((total, value, index) => total + value * [.2126, .7152, .0722][index], 0);
      const values = [luminance(style.color), luminance(style.backgroundColor)];
      return (Math.max(...values) + .05) / (Math.min(...values) + .05);
    }""")


def test_bundled_stale_confirmation_and_interrupted_admission(ledger):
    permission = approved("standard")
    ledger.register(permission)
    app = intake(ledger, [permission.entry_url])["applications"][0]["id"]
    received, release = Event(), Event()

    def hold_after_admission(point):
        if point == "after-native-submit":
            received.set()
            if release.wait(8):
                raise RuntimeError("Fictional receipt interruption")

    with Portal(DOCUMENT) as portal, sync_playwright() as engine:
        operator = NativeOperator(ledger, transport=portal.transport, visible=False)
        service = NexusServices(ledger.store, operator=operator)
        browser = engine.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        with server(service) as (site, token):
            page.goto(site + "/#open=" + token)
            expect(page.get_by_role("heading", name="Mission Control")).to_be_visible()
            review_application(page, app)
            choose(page, "Inspect application form").click()
            expect(choose(page, "Review submission approval")).to_be_visible(timeout=15000)
            approve_submission(page)
            choose(page, "Revoke approval").click()
            expect(choose(page, "Submit externally")).to_have_count(0)
            expect(page.get_by_text("No active approval", exact=True)).to_be_visible()
            approve_submission(page)
            choose(page, "Submit externally").click()
            dialog = page.get_by_role("dialog", name="Submit this application externally?")
            old = ledger.get(app)["digest"]
            expect(dialog.get_by_text(old, exact=True)).to_be_visible()
            ledger.store.save_profile(ledger.store.profile())
            with ThreadPoolExecutor(max_workers=1) as worker:
                [updated] = worker.submit(operator.work, app=app).result()
            assert updated["digest"] != old
            ledger.approve(app, updated["digest"], submit=True)
            dialog.get_by_role("button", name="Confirm external application submission").click()
            expect(page.get_by_role("alert")).to_have_text("This application changed after the review")
            assert portal.writes == []
            assert ledger.get(app)["state"] == State.APPROVAL_REQUIRED
            expect(choose(page, "Submit externally")).to_be_visible()

            operator.fault = hold_after_admission
            choose(page, "Submit externally").click()
            expect(dialog.get_by_text(updated["digest"], exact=True)).to_be_visible()
            try:
                with page.expect_response(lambda response: response.url.endswith("/api/action/application-submit")) as posted:
                    dialog.get_by_role("button", name="Confirm external application submission").click()
                identity = posted.value.json()["task"]["id"]
                assert received.wait(10)
                progress = page.get_by_role("progressbar", name="Local task progress")
                expect(progress).to_be_visible()
                with pytest.raises(BrowserTimeout):
                    progress.wait_for(state="hidden", timeout=200)
                task = page.evaluate("async id => (await fetch('/api/task/' + id)).json()", identity)
                trace = task["diagnostics"]
                assert (task["id"], task["status"], task["retryable"]) == (identity, "running", False)
                assert task["operation"] == "Application submit"
                assert trace["operation"] == "application-submit"
                assert trace["started_at"] and trace["operation_started_at"]
                assert trace["queue_wait_ms"] >= 0 and trace["operation_elapsed_ms"] > 0
                assert trace["database_completed"] > 0 and trace["database_total_ms"] > 0
                assert trace["browser_progress"] == "submit"
                assert trace["external_admission"] == "ats-request-admitted"
                assert trace["confirmation"] == "not-observed"
                assert "Avery Browser" not in json.dumps(trace) and old not in json.dumps(trace)
                assert [path for path, _ in portal.writes] == ["/standard/send"]
                print("Controlled poll timeout with one receive and running durable task:", json.dumps(trace, sort_keys=True))
                shot(page, "m112-interrupted-admission")
            finally:
                release.set()
            expect(page.get_by_role("alert")).to_contain_text("Fictional receipt interruption")
        fresh = Store(ledger.store.path)
        with server(NexusServices(fresh)) as (site, token):
            page.goto(site + "/#open=" + token)
            inbox(page)
            row = page.locator("li").filter(has_text="browser-interrupted-after-admission-no-retry")
            row.get_by_role("button", name="Review", exact=True).click()
            expect(choose(page, "Submit externally")).to_have_count(0)
            choose(page, "Check recorded submission evidence").click()
            expect(page.get_by_text("Completed.", exact=True)).to_be_visible()
            expect(page.get_by_text("Submission ambiguous", exact=True).first).to_be_visible()
            assert fresh.path == ledger.store.path
            assert portal.writes and len(portal.writes) == 1
        browser.close()


def test_bundled_keyboard_validation_pairing_and_session_expiry(tmp_path, monkeypatch):
    import hermes.nexus as nexus

    real_vault = nexus.SessionVault

    class FixtureVault(real_vault):
        def get(self, cookie):
            if expired.is_set():
                with self.lock:
                    self.active.clear()
            return super().get(cookie)

    expired = Event()
    monkeypatch.setattr(nexus, "SessionVault", FixtureVault)
    service = NexusServices(Store(tmp_path / "owner-ui.sqlite3"))
    with server(service) as (site, token), sync_playwright() as engine:
        browser = engine.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto(site + "/#open=" + token)
        expect(choose(page, "Refresh Mission Control")).to_be_enabled()
        expect(page.get_by_text("No open interventions.")).to_be_visible()
        navigation = page.get_by_role("navigation", name="Primary navigation")
        navigation.get_by_role("link", name="Settings", exact=True).click()
        stop = choose(page, "Activate emergency stop")
        assert contrast(stop) >= 4.5
        stop.focus()
        page.keyboard.press("Enter")
        dialog = page.get_by_role("dialog", name="Activate emergency stop?")
        expect(dialog).to_be_visible()
        expect(dialog.get_by_role("button", name="Close dialog")).to_be_focused()
        assert contrast(dialog.get_by_role("button", name="Confirm", exact=True)) >= 4.5
        for _ in range(4):
            page.keyboard.press("Tab")
            assert page.evaluate("document.activeElement === document.body || document.activeElement.closest('dialog[open]') !== null")
        page.keyboard.press("Control+k")
        expect(page.get_by_role("dialog")).to_have_count(1)
        assert not service.store.stopped()
        page.keyboard.press("Escape")
        expect(dialog).to_have_count(0)
        expect(stop).to_be_focused()
        outline = stop.evaluate("e => [getComputedStyle(e).outlineStyle, getComputedStyle(e).outlineWidth]")
        assert outline == ["solid", "2px"]
        shot(page, "m112-keyboard-focus")
        page.keyboard.press("Enter")
        dialog.get_by_role("button", name="Confirm", exact=False).click()
        expect(choose(page, "Clear emergency stop")).to_be_visible()
        assert service.store.stopped()
        page.get_by_text("Register exact browser permission", exact=True).click()
        permission = page.get_by_label("Reviewed permission JSON")
        permission.fill("{bad")
        choose(page, "Register permission").click()
        expect(permission).to_have_attribute("aria-invalid", "true")
        expect(permission).to_have_accessible_description("Enter valid JSON with the fields shown.")
        expect(page.get_by_role("alert")).to_have_text("Enter valid JSON with the fields shown.")
        choose(page, "Generate pairing token").click()
        expect(page.get_by_label("Extension pairing token")).to_be_visible()
        expect(choose(page, "Revoke pairing")).to_be_enabled()
        pairing = service.store.private_setting(PAIRING)
        pairing["expires"] = (utcnow() - timedelta(seconds=1)).isoformat()
        service.store.set_private_setting(PAIRING, pairing)
        page.reload()
        expect(choose(page, "Revoke pairing")).to_be_disabled()
        expect(page.get_by_label("Extension pairing token")).to_have_count(0)
        choose(page, "Generate pairing token").click()
        expect(choose(page, "Revoke pairing")).to_be_enabled()
        choose(page, "Revoke pairing").click()
        expect(choose(page, "Revoke pairing")).to_be_disabled()
        expect(page.get_by_label("Extension pairing token")).to_have_count(0)

        page.set_viewport_size({"width": 390, "height": 844})
        choose(page, "Toggle navigation").focus()
        page.keyboard.press("Enter")
        expect(navigation.get_by_role("link", name="Universal Intake")).to_be_visible()
        page.keyboard.press("Escape")
        expect(choose(page, "Toggle navigation")).to_have_attribute("aria-expanded", "false")
        shot(page, "m112-mobile-navigation")
        expired.set()
        choose(page, "Generate pairing token").click()
        expect(page.get_by_role("alert")).to_have_text("Your local session ended.")
        expect(page.get_by_role("navigation")).to_have_count(0)
        assert service.store.stopped()
        browser.close()


def test_bundled_authentication_and_missing_document_handoffs(ledger):
    profile = ledger.store.profile()
    ledger.store.save_profile(profile.model_copy(update={"resumes": ()}))
    standard, auth = approved("standard"), approved("auth")
    for permission in (standard, auth):
        ledger.register(permission)
    missing, checkpoint = [row["id"] for row in intake(ledger, [standard.entry_url, auth.entry_url])["applications"]]
    with Portal(DOCUMENT) as portal, sync_playwright() as engine:
        service = NexusServices(ledger.store, operator=NativeOperator(ledger, transport=portal.transport, visible=False))
        browser = engine.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        with server(service) as (site, token):
            page.goto(site + "/#open=" + token)
            expect(page.get_by_role("heading", name="Mission Control")).to_be_visible()
            review_application(page, missing)
            page.get_by_text("Unresolved requirements", exact=True).click()
            expect(page.get_by_text("Register a verified résumé for the target role", exact=False)).to_be_visible()
            choose(page, "Inspect application form").click()
            expect(page.get_by_text("Human input required", exact=True).first).to_be_visible()
            expect(choose(page, "Review submission approval")).to_have_count(0)
            review_application(page, checkpoint)
            choose(page, "Inspect application form").click()
            expect(page.get_by_text("Complete reviewed owner sign in", exact=True)).to_be_visible()
            expect(page.get_by_role("link", name="Open manual handoff")).to_have_attribute("href", auth.entry_url)
            expect(choose(page, "Submit externally")).to_have_count(0)
            page.get_by_role("link", name="Candidate Intelligence", exact=True).click()
            page.get_by_label("Reviewed PDF").set_input_files({"name": "owner-review.pdf", "mimeType": "application/pdf", "buffer": DOCUMENT})
            page.get_by_label("Label", exact=True).fill("Reviewed fictional role document")
            page.get_by_label("Software engineering", exact=False).check()
            choose(page, "Register approved résumé").click()
            expect(page.get_by_text("Reviewed fictional role document", exact=True)).to_be_visible()
            review_application(page, missing)
            choose(page, "Prepare application").click()
            expect(page.get_by_role("link", name="Export approved résumé")).to_be_visible()
            choose(page, "Inspect application form").click()
            expect(choose(page, "Review submission approval")).to_be_visible()
            expect(choose(page, "Submit externally")).to_have_count(0)
            assert not portal.writes
        restored = NexusServices(Store(ledger.store.path))
        with server(restored) as (site, token):
            page.goto(site + "/#open=" + token)
            expect(page.get_by_role("heading", name="Mission Control")).to_be_visible()
            review_application(page, checkpoint)
            expect(page.get_by_text("Complete reviewed owner sign in", exact=True)).to_be_visible()
            expect(choose(page, "Submit externally")).to_have_count(0)
            review_application(page, missing)
            expect(page.get_by_text("Reviewed fictional role document", exact=True)).to_be_visible()
            assert not portal.writes
        browser.close()


def test_bundled_mail_account_switch_and_changed_deadline(owner):
    class SecondMailbox(MailAPI):
        def handle(self, method, path, headers, raw):
            reply = super().handle(method, path, headers, raw)
            if headers["X-Test-Upstream"] == "openidconnect.googleapis.com":
                return 200, {}, {"sub": "different-fixture-owner", "email": "other@example.org", "email_verified": True}
            if path.endswith("/profile"):
                return 200, {}, {**reply[2], "emailAddress": "other@example.org"}
            return reply

    store, _ = owner
    subject = "First fictional interview invitation"
    new_subject = "Second mailbox fictional interview invitation"
    shared = "opaque-message"
    with MailAPI() as first, SecondMailbox() as second, sync_playwright() as engine:
        for fixture, title in ((first, subject), (second, new_subject)):
            fixture.initial = [shared]
            fixture.messages[shared] = message(shared, "fictional-thread", title,
                                               "We invite you to a panel interview. No candidate identifier was provided.",
                                               sender="team@another-employer.example")
        connect_test(store, first, "read")
        original = configured(store).account
        service = NexusServices(store)
        service.sentinel.sync(Gmail(store, transport=first.transport))
        service.axon.stage(SourceInput(text="Company: Cedar Science\nRole: Data Engineer\nDeadline: 2028-04-02."))
        browser = engine.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        with server(service) as (site, token):
            page.goto(site + "/#open=" + token)
            page.get_by_role("link", name="Communications", exact=True).click()
            page.get_by_text(subject, exact=True).locator("../..").get_by_role("button", name="Review message").click()
            dialog = page.get_by_role("dialog", name="Review recruitment message")
            expect(dialog.get_by_text(subject, exact=True)).to_be_visible()
            disconnect(store, transport=first.transport)
            connect(store, OAUTH, "other@example.org", ["read"], transport=second.transport, callback=second.browser)
            replacement = configured(store).account
            assert original != replacement
            service.sentinel.sync(Gmail(store, transport=second.transport))
            dialog.get_by_label("Decision").select_option("unrelated")
            dialog.get_by_role("button", name="Save association review").click()
            expect(dialog.get_by_role("alert")).to_have_text("The reviewed Gmail connection changed. Open the message again.")
            assert service.sentinel.messages(replacement)[0]["action"] != "unrelated"
            assert service.sentinel.messages(original)[0]["action"] != "unrelated"
            dialog.get_by_role("button", name="Close dialog").click()
            inbox(page)
            expect(page.get_by_text(new_subject, exact=True)).to_be_visible()
            expect(page.get_by_text(subject, exact=True)).to_have_count(0)
            deadline = page.locator("li").filter(has_text="Deadline needs review").filter(has_text="2028-04-02")
            deadline.get_by_role("button", name="Review", exact=True).click()
            dates = page.get_by_role("dialog", name="Review deadline and time zone")
            dates.get_by_label("Calendar date", exact=True).fill("2028-04-04")
            dates.get_by_label("Evidence for this date").fill("Fictional issuer first verified date")
            dates.get_by_role("button", name="Save reviewed date").click()
            expect(page.get_by_text("Owner evidence · Fictional issuer first verified date")).to_be_visible()
            service.axon.stage(SourceInput(text="Company: Cedar Science\nRole: Data Engineer\nDeadline: 2028-04-12."))
        with server(NexusServices(Store(store.path))) as (site, token):
            page.goto(site + "/#open=" + token)
            inbox(page)
            row = page.locator("li").filter(has_text="Deadline needs review").filter(has_text="2028-04-12")
            row.get_by_role("button", name="Review", exact=True).click()
            expect(page.get_by_role("dialog", name="Review deadline and time zone").get_by_text(
                "Deadline: 2028-04-12", exact=False)).to_be_visible()
            assert any(item["date_only"] == "2028-04-04" and item["owner_date_evidence"] for item in service.views.deadlines())
            assert not first.writes and not second.writes
        browser.close()


def test_bundled_competing_source_reviews_and_candidate_revision(ledger):
    standard, other = approved("standard"), approved("auth")
    for permission in (standard, other):
        ledger.register(permission)
    text = (f"Company: Cedar Lab or Rowan Lab\nRole: Software Engineer\n"
            f"C++ and Kotlin are both mandatory for this role.\nApply: {standard.entry_url}\nApply: {other.entry_url}")
    service = NexusServices(ledger.store)
    with server(service) as (site, token), sync_playwright() as engine:
        browser = engine.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        first = context.new_page()
        first.goto(site + "/#open=" + token)
        expect(first.get_by_role("heading", name="Mission Control")).to_be_visible()
        other_tab = context.new_page()
        other_tab.goto(site + "/#intake")
        first.get_by_role("link", name="Universal Intake").click()
        for page, employer, destination in ((first, "Cedar Lab", standard.entry_url), (other_tab, "Rowan Lab", other.entry_url)):
            page.get_by_label("Opportunity text or links").fill(text)
            choose(page, "Preview extraction").click()
            row = page.locator(".review-row").filter(has_text="Software Engineer")
            expect(row).to_have_count(1)
            row.get_by_label("Employer", exact=True).fill(employer)
            row.get_by_label("Application link").select_option(destination)

        choose(first, "Import reviewed selection").click()
        expect(first.get_by_role("heading", name="Import outcomes")).to_be_visible()
        [reviewed] = service.axon.list(limit=20)["items"]
        assert reviewed["reviewed"]["employer"] == "Cedar Lab"
        assert reviewed["reviewed"]["link"] == standard.entry_url
        app = reviewed["application"]
        choose(other_tab, "Import reviewed selection").click()
        expect(other_tab.get_by_role("heading", name="Import outcomes")).to_be_visible()
        saved = service.axon.detail(reviewed["proposal"]["id"])
        assert saved["application"] == app
        assert saved["reviewed"]["employer"] == "Cedar Lab"
        assert saved["reviewed"]["link"] == standard.entry_url
        assert ledger.get(app)["url"] == standard.posting_url
        assert len(ledger.rows()) == 1
        review_application(first, app)
        expect(first.get_by_text("Unknown", exact=True).first).to_be_visible()
        first.get_by_role("link", name="Candidate Intelligence", exact=True).click()
        other_tab.get_by_role("link", name="Candidate Intelligence", exact=True).click()
        for page, skills in ((first, ["C++", "Kotlin"]), (other_tab, ["Go"])):
            page.get_by_label("Import evidence document").set_input_files(
                {"name": "evidence.json", "mimeType": "application/json",
                 "buffer": json.dumps({"facts": [{"key": "skills", "value": skills}]}).encode()})
            choose(page, "Extract facts for review").click()
            page.get_by_role("checkbox", name="skills · " + ", ".join(skills)).check()
        choose(first, "Verify selected facts").click()
        expect(first.get_by_role("button", name="Verify selected facts")).to_have_count(0)
        choose(other_tab, "Verify selected facts").click()
        expect(other_tab.get_by_role("alert")).to_have_text("Candidate profile changed. Review the staged document again")
        review_application(first, app)
        expect(first.get_by_text("Candidate evidence changed or expired.", exact=False)).to_be_visible()
        expect(first.get_by_text("Review required", exact=True).first).to_be_visible()
        choose(first, "Prepare application").click()
        expect(first.get_by_text("Satisfied", exact=True).first).to_be_visible()
        assert ledger.report(app).get("attempt") is None
        browser.close()


def test_bundled_batch_skips_revoked_entry_and_retries_interrupted_discovery(ledger):
    standard, uncertain = approved("standard"), approved("ambiguous")
    for permission in (standard, uncertain):
        ledger.register(permission)
    applications = [row["id"] for row in intake(ledger, [standard.entry_url, uncertain.entry_url])["applications"]]
    reads = []

    def public_feed(url):
        reads.append(url)
        return api_response([greenhouse("fictional", 501, "Fictional Platform Software Engineer", "Python")])

    with Portal(DOCUMENT) as portal, sync_playwright() as engine:
        hunter = Hunter(ledger.store, fetch=public_feed)
        hunter.register(enterprise("fictional", "Cedar Science"))
        service = NexusServices(ledger.store, hunter=hunter, operator=NativeOperator(ledger, transport=portal.transport, visible=False))
        interrupted = service.tasks.submit("discovery-company", {"id": "fictional"})["id"]
        with ledger.store.connect(write=True) as db:
            db.execute("UPDATE nexus_tasks SET status='running' WHERE id=?", (interrupted,))
        browser = engine.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        with server(service) as (site, token):
            page.goto(site + "/#open=" + token)
            navigation = page.get_by_role("navigation", name="Primary navigation")
            navigation.get_by_role("link", name="System Health", exact=True).click()
            row = page.locator("li").filter(has_text=interrupted)
            expect(row.get_by_text("Interrupted", exact=True)).to_be_visible()
            assert not reads
            with page.expect_response(lambda reply: reply.url.endswith("/api/action/task-retry")) as retried:
                row.get_by_role("button", name="Retry safe task").click()
            retry_id = retried.value.json()["result"]["id"]
            result = page.evaluate("""async id => {
                for (let index = 0; index < 100; index++) {
                    const task = await (await fetch('/api/task/' + id)).json();
                    if (!['queued', 'running'].includes(task.status)) return task;
                    await new Promise(resolve => setTimeout(resolve, 50));
                }
                return null;
            }""", retry_id)
            assert result and result["status"] == "complete" and reads
            expect(row.get_by_text("Interrupted", exact=True)).to_be_visible()
            choose(page, "Refresh").click()
            expect(page.locator("li").filter(has_text=retry_id).get_by_text("Complete", exact=True)).to_be_visible()
            for app in applications:
                review_application(page, app)
                choose(page, "Inspect application form").click()
                expect(choose(page, "Review submission approval")).to_be_visible(timeout=15000)
                approve_submission(page)
            navigation.get_by_role("link", name="Applications", exact=True).click()
            rows = page.locator("tbody").get_by_role("checkbox")
            expect(rows).to_have_count(2)
            rows.nth(0).check()
            rows.nth(1).check()
            choose(page, "Review batch execution").click()
            review = page.get_by_role("dialog", name="Review exact batch actions")
            confirm = review.get_by_role("button", name="Confirm external batch submissions")
            expect(confirm).to_be_enabled()
            ledger.revoke_grant(applications[1])
            confirm.click()
            expect(page.get_by_role("heading", name="Batch outcomes")).to_be_visible(timeout=18000)
            page.get_by_text("Operation evidence", exact=True).click()
            expect(page.get_by_text("Review and authorize this exact browser action", exact=False)).to_be_visible()
            assert [path for path, _ in portal.writes] == ["/standard/send"]
            assert ledger.report(applications[0])["state"] == State.SUBMISSION_VERIFIED
            assert ledger.report(applications[1]).get("attempt") is None
        browser.close()
