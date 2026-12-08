"""Production-bundle intervention routing and controlled ambiguous mail recovery."""

import pytest
from playwright.sync_api import expect, sync_playwright

from hermes.axon import Review, SourceInput
from hermes.gmail import Gmail
from hermes.liaison import SendState
from hermes.applicant_policy import Level
from hermes.mock_portal import synthetic_pdf
from hermes.models import Availability, Job, State
from hermes.nexus_services import NexusServices
from hermes.perception import Control
from hermes.screening import observe
from hermes.store import Conflict, Store
from m7_api import MailAPI, message
from test_m10 import server, shot
from test_m7 import connect_test, owner


def inbox(page):
    page.get_by_role("navigation").get_by_role("link", name="Interventions", exact=True).click()
    expect(page.get_by_role("heading", name="Review inbox")).to_be_visible()


def test_ambiguous_mail_inbox_reconciles_after_restart_without_replay(owner):
    store, liaison = owner
    with MailAPI() as mail, sync_playwright() as engine:
        connect_test(store, mail, "read", "draft", "send")
        gmail = Gmail(store, transport=mail.transport)
        draft = liaison.prepare("app-one", "recruiter", "recruiter", subject="Fictional recovery message")
        identity = draft["manifest"]["id"]
        grant = liaison.approve(gmail, {identity: draft["digest"]})
        mail.drop_response = True
        result = liaison.send(gmail, identity, grant)
        assert result["state"] == SendState.SEND_AMBIGUOUS and mail.writes == ["messages/send"]
        original_sent = dict(mail.sent)
        mail.sent.clear()
        with pytest.raises(Conflict):
            liaison.publish_draft(gmail, identity, draft["digest"])

        browser = engine.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        page = browser.new_page(viewport={"width": 1360, "height": 880})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        with server(NexusServices(store, mail_client=lambda: Gmail(store, transport=mail.transport))) as (site, token):
            page.goto(site + "/#open=" + token)
            inbox(page)
            row = page.locator("li").filter(has_text="Email delivery needs reconciliation")
            expect(row.get_by_text("Review the exact draft and available sent-copy evidence")).to_be_visible()
            row.get_by_role("button", name="Review", exact=True).click()
            expect(page.get_by_role("heading", name="Exact message review")).to_be_visible()
            expect(page.get_by_text("Fictional recovery message", exact=True).first).to_be_visible()
            expect(page.get_by_role("button", name="Send reviewed email")).to_have_count(0)
            expect(page.get_by_role("button", name="Create Gmail draft")).to_have_count(0)
            page.get_by_role("button", name="Reconcile with Gmail").click()
            expect(page.get_by_text("Completed.", exact=True)).to_be_visible()
            expect(page.get_by_text("Send ambiguous", exact=True)).to_be_visible()
            shot(page, "recovery-ambiguous-mail")
            assert mail.writes == ["messages/send"]

        mail.sent.update(original_sent)
        recovered = Store(store.path)
        with server(NexusServices(recovered, mail_client=lambda: Gmail(recovered, transport=mail.transport))) as (site, token):
            page.goto(site + "/#open=" + token)
            inbox(page)
            page.locator("li").filter(has_text="Email delivery needs reconciliation").get_by_role("button", name="Review", exact=True).click()
            expect(page.get_by_role("heading", name="Exact message review")).to_be_visible()
            page.get_by_role("button", name="Reconcile with Gmail").click()
            expect(page.get_by_text("Sent verified", exact=True)).to_be_visible(timeout=15000)
            inbox(page)
            expect(page.get_by_text("Email delivery needs reconciliation")).to_have_count(0)
            assert mail.writes == ["messages/send"]
        assert not errors
        browser.close()


def test_production_resume_registration_and_intervention_deferral_survive_restart(tmp_path):
    store = Store(tmp_path / "workflow.sqlite3")
    service = NexusServices(store)
    service.axon.stage(SourceInput(text="Company: Cedar Lab or Rowan Lab\nRole: Fictional Application Researcher"))
    with sync_playwright() as engine:
        browser = engine.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        page = browser.new_page(viewport={"width": 1600, "height": 900})
        with server(service) as (site, token):
            page.goto(site + "/#open=" + token)
            page.get_by_role("navigation").get_by_role("link", name="Candidate Intelligence").click()
            expect(page.get_by_text("Import an evidence document or review your existing HERMES profile.")).to_be_visible()
            page.get_by_label("Reviewed PDF").set_input_files(
                {"name": "reviewed.pdf", "mimeType": "application/pdf", "buffer": synthetic_pdf("Fictional review")}
            )
            page.get_by_label("Label", exact=True).fill("Fictional reviewed role résumé")
            page.get_by_label("Systems engineering", exact=False).check()
            page.get_by_role("button", name="Register approved résumé").click()
            expect(page.get_by_text("Fictional reviewed role résumé", exact=True)).to_be_visible()
            shot(page, "recovery-registered-resume")
            inbox(page)
            row = page.locator("li").filter(has_text="Fictional Application Researcher")
            expect(row.get_by_role("button", name="Review", exact=True)).to_be_visible()
            row.get_by_role("button", name="Defer 24h").click()
            expect(row).to_have_count(0)
        with server(NexusServices(Store(store.path))) as (site, token):
            page.goto(site + "/#open=" + token)
            inbox(page)
            expect(page.get_by_text("Fictional Application Researcher", exact=True)).to_have_count(0)
            page.get_by_role("navigation").get_by_role("link", name="Candidate Intelligence").click()
            expect(page.get_by_text("Fictional reviewed role résumé", exact=True)).to_be_visible()
        browser.close()


def test_dashboard_handoffs_keep_five_intervention_states_out_of_execution(tmp_path):
    store = Store(tmp_path / "handoff.sqlite3")
    service = NexusServices(store)
    fixtures = [
        ("Eligibility awaiting verification", State.HUMAN_INPUT_REQUIRED, "Eligibility needs verified evidence"),
        ("Missing application document", State.HUMAN_INPUT_REQUIRED, "Review required supporting document"),
        ("Employer login checkpoint", State.AUTHENTICATION_REQUIRED, "The portal requires owner authentication"),
        ("Stale approved form", State.APPROVAL_REQUIRED, "Previous approval was invalidated"),
        ("Uncertain delivery receipt", State.SUBMISSION_AMBIGUOUS, "No independent receipt is available"),
    ]
    for index, (title, state, reason) in enumerate(fixtures):
        target = f"https://example.com/fictional/{index}"
        posting = Job(platform="tenant-static", key=f"handoff-{index}", employer="Fictional Handoff", role=title,
                      url=target, availability=Availability.ACTIVE)
        service.applicant.add("fictional", posting.key, target, None, Level.L1, state, reason,
                              {"posting": posting.model_dump(mode="json"), "handoff_url": target,
                               "profile_revision": 0, "unresolved": [reason]})

    with sync_playwright() as engine:
        browser = engine.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        with server(service) as (site, token):
            page.goto(site + "/#open=" + token)
            for index, (title, _, reason) in enumerate(fixtures):
                inbox(page)
                row = page.locator("li").filter(has_text=title)
                expect(row.get_by_text(reason)).to_be_visible()
                row.get_by_role("button", name="Review", exact=True).click()
                expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()
                expect(page.get_by_role("link", name="Open manual handoff")).to_have_attribute("href", "https://example.com/fictional/" + str(index))
                expect(page.get_by_role("button", name="Submit externally")).to_have_count(0)
            shot(page, "recovery-application-handoff")
        with server(NexusServices(Store(store.path))) as (site, token):
            page.goto(site + "/#open=" + token)
            inbox(page)
            for title, _, reason in fixtures:
                expect(page.locator("li").filter(has_text=title).get_by_text(reason)).to_be_visible()
        browser.close()


def test_exact_mail_and_deadline_reviews_remain_resolved_across_restart(owner):
    store, _ = owner
    with MailAPI() as mail, sync_playwright() as engine:
        connect_test(store, mail, "read")
        mail.initial = ["fixture-one"]
        mail.messages["fixture-one"] = message("fixture-one", "thread-fixture", "Fictional panel interview invitation",
                                                "We invite you to a panel interview. No candidate identifier was provided.",
                                                sender="team@another-employer.example")
        service = NexusServices(store, mail_client=lambda: Gmail(store, transport=mail.transport))
        service.sentinel.sync(Gmail(store, transport=mail.transport))
        service.axon.stage(SourceInput(text="Company: Cedar Science\nRole: Data Engineer\nDeadline: 2028-04-02."))
        browser = engine.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        page = browser.new_page()
        with server(service) as (site, token):
            page.goto(site + "/#open=" + token)
            inbox(page)
            message_row = page.locator("li").filter(has_text="Fictional panel interview invitation")
            expect(message_row).to_be_visible()
            message_row.get_by_role("button", name="Review", exact=True).click()
            dialog = page.get_by_role("dialog", name="Review recruitment message")
            expect(dialog.get_by_text("Fictional panel interview invitation", exact=True)).to_be_visible()
            dialog.get_by_label("Decision").select_option("unrelated")
            dialog.get_by_role("button", name="Save association review").click()
            expect(dialog).to_have_count(0)
            inbox(page)
            expect(message_row).to_have_count(0)
            deadline_row = page.locator("li").filter(has_text="Deadline needs review").filter(has_text="2028-04-02")
            deadline_row.get_by_role("button", name="Review", exact=True).click()
            deadline_dialog = page.get_by_role("dialog", name="Review deadline and time zone")
            expect(deadline_dialog.get_by_text("Deadline: 2028-04-02", exact=False)).to_be_visible()
            deadline_dialog.get_by_label("Calendar date", exact=True).fill("2028-04-04")
            deadline_dialog.get_by_label("Evidence for this date").fill("Fictional issuer confirmed the corrected date")
            deadline_dialog.get_by_role("button", name="Save reviewed date").click()
            expect(page.get_by_text("Owner evidence · Fictional issuer confirmed the corrected date")).to_be_visible()
            shot(page, "recovery-deadline-evidence")
        fresh = Store(store.path)
        with server(NexusServices(fresh, mail_client=lambda: Gmail(fresh, transport=mail.transport))) as (site, token):
            page.goto(site + "/#open=" + token)
            inbox(page)
            expect(message_row).to_have_count(0)
            expect(page.locator("li").filter(has_text="Deadline needs review").filter(has_text="2028-04-02")).to_have_count(0)
        assert not mail.writes
        browser.close()


def test_application_draft_rejects_informational_address_in_same_source_line(owner):
    store, _ = owner
    service = NexusServices(store)
    [opportunity] = service.axon.stage(SourceInput(text=(
        "Company: Fictional Address Lab\nRole: Backend Engineer\n"
        "Email your application to applications@fictional-lab.example; support requests go to help@fictional-lab.example."
    )))["opportunities"]
    identity = opportunity["proposal"]["id"]
    service.axon.commit([Review(id=identity)])
    with server(service) as (site, token), sync_playwright() as engine:
        browser = engine.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        page = browser.new_page()
        page.goto(site + "/#open=" + token)
        expect(page.get_by_role("heading", name="Mission Control", exact=True)).to_be_visible()
        page.evaluate("(identity) => { location.hash = 'opportunities/' + identity; }", identity)
        expect(page.get_by_role("heading", name="Backend Engineer", exact=True)).to_be_visible()
        recipient = page.get_by_label("Reviewed recipient")
        recipient.select_option("help@fictional-lab.example")
        page.get_by_role("button", name="Prepare exact email draft").click()
        expect(page.get_by_text("The application instructions do not identify this exact recipient", exact=False)).to_be_visible()
        assert not service.views.communications()["drafts"]
        recipient.select_option("applications@fictional-lab.example")
        page.get_by_role("button", name="Prepare exact email draft").click()
        page.get_by_role("button", name="Review exact email draft").click()
        expect(page.get_by_role("heading", name="Exact message review")).to_be_visible()
        expect(page.get_by_text("applications@fictional-lab.example", exact=True).first).to_be_visible()
        expect(page.get_by_role("button", name="Send reviewed email")).to_have_count(0)
        [draft] = service.views.communications()["drafts"]
        identity = draft["id"]
        browser.close()
    restored = NexusServices(Store(store.path))
    with server(restored) as (site, token), sync_playwright() as engine:
        browser = engine.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        page = browser.new_page()
        page.goto(site + "/#open=" + token)
        expect(page.get_by_role("heading", name="Mission Control", exact=True)).to_be_visible()
        page.evaluate("(identity) => { location.hash = 'communications/' + identity; }", identity)
        expect(page.get_by_text("applications@fictional-lab.example", exact=True).first).to_be_visible()
        expect(page.get_by_role("button", name="Send reviewed email")).to_have_count(0)
        assert restored.views.communications()["drafts"][0]["account"] == "offline"
        browser.close()


def test_screening_resolutions_persist_and_changed_context_returns_for_review(owner):
    store, _ = owner
    service = NexusServices(store)
    job = Job(platform="tenant-static", key="fixture-screen", employer="Fictional Review Lab", role="Software Engineer",
              url="https://example.com/fictional/screening", availability=Availability.ACTIVE)
    ordinary = Control(id="skill", name="skill", label="Which language did you use?", kind="text", required=True,
                       enabled=True, visible=True, locator_strategy="review", context="Course project")
    sensitive = ordinary.model_copy(update={"id": "authorization", "name": "authorization",
                                            "label": "What is your work authorization?", "context": "Declarations"})
    observe(store, "screen-fixture", job, ordinary)
    observe(store, "screen-fixture", job, sensitive)
    supporting = store.profile().general_facts()["skills"]
    with sync_playwright() as engine:
        browser = engine.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        page = browser.new_page()
        with server(service) as (site, token):
            page.goto(site + "/#open=" + token)
            inbox(page)
            ordinary_row = page.locator("li").filter(has_text=ordinary.label)
            ordinary_row.get_by_role("button", name="Review", exact=True).click()
            dialog = page.get_by_role("dialog", name="Review screening question")
            expect(dialog.get_by_text("Course project", exact=False)).to_be_visible()
            dialog.get_by_label("Reviewed answer").fill(", ".join(supporting.value))
            dialog.get_by_label("Verified candidate fact IDs").fill(str(supporting.id))
            dialog.get_by_role("button", name="Record scoped decision").click()
            expect(ordinary_row).to_have_count(0)
            protected_row = page.locator("li").filter(has_text=sensitive.label)
            protected_row.get_by_role("button", name="Review", exact=True).click()
            expect(dialog.get_by_label("Reviewed answer")).to_have_count(0)
            shot(page, "recovery-protected-screening")
            dialog.get_by_role("button", name="Record scoped decision").click()
            expect(protected_row).to_have_count(0)
        fresh = Store(store.path)
        assert fresh.profile().answers and fresh.profile().screening_denials
        observe(fresh, "screen-fixture", job, ordinary.model_copy(update={"context": "Different professional requirement"}))
        changed_protected = sensitive.model_copy(update={"context": "Different owner declaration jurisdiction"})
        observe(fresh, "screen-fixture", job, changed_protected)
        with server(NexusServices(fresh)) as (site, token):
            page.goto(site + "/#open=" + token)
            inbox(page)
            expect(page.locator("li").filter(has_text=ordinary.label).get_by_text("Different professional requirement")).to_be_visible()
            protected_row = page.locator("li").filter(has_text=sensitive.label)
            expect(protected_row).to_have_count(1)
            expect(protected_row.get_by_text(changed_protected.context, exact=True)).to_be_visible()
            protected_row.get_by_role("button", name="Review", exact=True).click()
            expect(dialog.get_by_label("Reviewed answer")).to_have_count(0)
            expect(dialog.get_by_label("Decision").locator("option")).to_have_count(1)
            expect(dialog.get_by_label("Decision")).to_have_value("never")
        browser.close()
