"""Mission Control verification against SQLite, Chromium and isolated service contracts."""

import os
import secrets
import socket
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

from hermes.applicant_browser import NativeOperator
from hermes.applicant_workflow import intake
from hermes.axon import Axon
from hermes.axon_capture import ORIGIN as EXTENSION_ORIGIN
from hermes.gmail import Gmail
from hermes.liaison import Contact
from hermes.models import Availability, Job, State
from hermes.nexus import create_app
from hermes.nexus_services import NexusServices
from hermes.nexus_tasks import TaskQueue
from hermes.privacy import delete_owner_data
from hermes.resolver import Resolution, official
from hermes.store import Conflict, Store
from m47_portal import Portal
from m7_api import MailAPI
from test_m47 import DOCUMENT, approved, ledger
from test_m7 import connect_test

TOKEN = "Q" * 43
ORIGIN = "http://127.0.0.1:8765"
PUBLIC = "https://job-boards.greenhouse.io/fictional/jobs/321"


def fixture_lookup(platform, url):
    return Job(platform=platform, key=official(url)[1], url=url, apply_url=url,
               employer="Meridian Lab", role="Software Engineer", description="Requirements: Python.",
               availability=Availability.ACTIVE)


def fake_resolve(url):
    match = official(url)
    if not match:
        return Resolution(url=url, canonical_key=url, state="UNSUPPORTED", reason="controlled manual route", page_type="landing")
    return Resolution(url=url, official_url=url, canonical_key=match[1], platform=match[2], state="RESOLVED", reason="controlled posting", page_type="posting")


def unlock_http(client):
    res = client.post("/api/bootstrap", headers={"Origin": ORIGIN}, json={"token": TOKEN})
    assert res.status_code == 200
    # TestClient implements the standard Secure-cookie behavior for HTTP. Chromium treats loopback as trustworthy.
    assert "HttpOnly" in res.headers["set-cookie"] and "SameSite=strict" in res.headers["set-cookie"] and "Secure" in res.headers["set-cookie"]
    cookies = client.cookies.jar
    cookie = next(iter(cookies)).value
    client.headers["Cookie"] = "hermes_nexus=" + cookie
    return {"Origin": ORIGIN, "X-Hermes-CSRF": res.json()["csrf"]}


def action(client, headers, name, value, *, wait=True):
    response = client.post("/api/action/" + name, json=value, headers=headers)
    if response.status_code != 202 or not wait:
        return response
    task = response.json()["task"]
    for _ in range(240):
        result = client.get("/api/task/" + task["id"])
        assert result.status_code == 200
        task = result.json()
        if task["status"] not in {"queued", "running"}:
            return task
        time.sleep(0.08)
    pytest.fail(f"Task did not finish: {task['action']}")


def test_local_session_and_authorization_boundaries(tmp_path):
    service = NexusServices(Store(tmp_path / "security.sqlite3"))
    with TestClient(create_app(service.store, TOKEN, services=service), base_url=ORIGIN) as client:
        assert client.get("/healthz").json() == {"status": "running"}
        assert client.get("/api/overview").status_code == 401
        assert client.get("/api/overview", headers={"Host": "evil.example:8765"}).status_code == 421
        assert client.post("/api/bootstrap", json={"token": TOKEN}, headers={"Origin": "https://evil.example"}).status_code == 403
        assert "frame-ancestors 'none'" in client.get("/").headers["content-security-policy"]
        headers = unlock_http(client)
        assert client.post("/api/bootstrap", json={"token": TOKEN}, headers={"Origin": ORIGIN}).status_code == 403
        assert client.get("/api/overview").headers["cache-control"] == "no-store"
        assert client.get("/api/overview", headers={"Origin": EXTENSION_ORIGIN}).status_code == 403
        assert client.get("/api/overview", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
        assert client.post("/api/action/stop", json={"enabled": True}, headers={"Origin": ORIGIN}).status_code == 403
        assert client.post("/api/action/stop", json={"enabled": True}, headers={**headers, "Origin": "http://127.0.0.1:9999"}).status_code == 403
        upload = client.post("/api/action/candidate-stage", json={"filename": "../secret", "data": "cGxhaW4="}, headers=headers)
        assert upload.status_code == 422 and "../secret" not in upload.text
        oversized = client.post("/api/action/intake-stage", json={"text": "x"}, headers={**headers, "Content-Length": "13000000"})
        assert oversized.status_code == 413
        denied = client.post("/api/action/application-submit", headers=headers, json={"id": "missing", "approved": True})
        assert denied.status_code == 422
        assert client.get("/api/settings").status_code == 200
        assert client.post("/api/logout", json={}, headers=headers).status_code == 200
        assert client.get("/api/overview").status_code == 401


def test_durable_tasks_cancel_and_recover_without_external_replay(tmp_path):
    store = Store(tmp_path / "tasks.sqlite3")
    observed = []
    queue = TaskQueue(store, lambda name, payload, progress: observed.append(name))
    queued = queue.submit("intake-stage", {"text": "independent record"})
    cancelled = queue.submit("application-submit", {"id": "fictional-app"})
    ambiguous = queue.submit("mail-send", {"id": "fictional-draft"})
    retryable = queue.submit("mail-sync", {})
    with store.connect(write=True) as db:
        db.execute("UPDATE nexus_tasks SET status='running' WHERE id IN (?,?)", (ambiguous["id"], retryable["id"]))
    assert queue.cancel(cancelled["id"])["status"] == "cancelled"
    queue.recover()
    assert queue.get(ambiguous["id"])["status"] == "needs-reconciliation"
    assert not queue.get(ambiguous["id"])["retryable"]
    with pytest.raises(Conflict):
        queue.retry(ambiguous["id"])
    assert queue.get(retryable["id"])["retryable"] and observed == []
    assert queue.get(queued["id"])["status"] == "queued"


def test_owner_purge_clears_new_private_records(tmp_path):
    from hermes.axon import SourceInput

    store = Store(tmp_path / "records.sqlite3")
    service = NexusServices(store)
    result = service.axon.stage(SourceInput(text="Employer: Fictional Research\nRole: Engineer"))
    task = service.tasks.submit("intake-stage", {"text": "private owner evidence"})
    stats = delete_owner_data(store)
    assert stats["owner_private_data_deleted"]
    assert service.axon.list()["total"] == 0
    assert service.tasks.get(task["id"])["status"] == "cancelled"
    with pytest.raises(Conflict):
        service.axon.original(result["source"]["id"])


def test_controlled_approval_browser_mail_and_recruitment(ledger):
    store = ledger.store
    standard, ambiguous = approved("standard"), approved("ambiguous")
    for permission in (standard, ambiguous):
        ledger.register(permission)
    [app, uncertain] = [row["id"] for row in intake(ledger, [standard.entry_url, ambiguous.entry_url])["applications"]]
    with Portal(DOCUMENT) as portal, MailAPI() as mail:
        connect_test(store, mail, "read", "draft", "send")
        mail_client = lambda: Gmail(store, transport=mail.transport)
        service = NexusServices(store, operator=NativeOperator(ledger, transport=portal.transport, visible=False), mail_client=mail_client)
        with TestClient(create_app(store, TOKEN, services=service), base_url=ORIGIN) as client:
            headers = unlock_http(client)
            assert not portal.writes and not mail.writes
            assert action(client, headers, "application-inspect", {"id": app})["status"] == "complete"
            view = client.get("/api/application/" + app).json()
            assert view["manifest"] and not view["authorization"]["submit"]
            digest = view["application"]["digest"]
            reviewed = {"id": app, "digest": digest}
            unapproved = action(client, headers, "application-submit", reviewed)
            assert unapproved["status"] == "failed" and portal.writes == []
            assert action(client, headers, "application-approve", {"id": app, "digest": "a" * 64, "operation": "submit"}).status_code == 409
            assert action(client, headers, "application-approve", {"id": app, "digest": digest, "operation": "submit"}).status_code == 200
            action(client, headers, "stop", {"enabled": True})
            assert action(client, headers, "application-submit", reviewed).status_code == 409
            action(client, headers, "stop", {"enabled": False})
            done = action(client, headers, "application-submit", reviewed)
            assert done["status"] == "complete" and done["result"][0]["state"] == State.SUBMISSION_VERIFIED and len(portal.writes) == 1
            repeat = action(client, headers, "application-submit", reviewed)
            assert repeat["status"] == "failed" and len(portal.writes) == 1
            event = action(client, headers, "application-event", {"id": app, "outcome": "INTERVIEW_REQUESTED", "evidence": "Fictional interview invitation"})
            assert event["result"]["current"] == "INTERVIEW_REQUESTED"
            assert client.get("/api/overview").json()["metrics"]["interviews"] == 1
            assert client.get("/api/application/" + app + "/resume").content == DOCUMENT
            assert action(client, headers, "application-cancel", {"id": app}).status_code == 409
            service.liaison.register(Contact(id="reviewed", name="Fictional Recruiter", employer=standard.employer,
                                             email="team@jobs.example.org", verification="owner-provided", source="Isolated protocol test"))
            draft = action(client, headers, "mail-draft", {"application": app, "contact": "reviewed", "category": "recruiter"})["result"]
            mail_id = draft["manifest"]["id"]
            assert not mail.writes
            assert action(client, headers, "mail-approve", {"id": mail_id, "digest": "a" * 64}).status_code == 409
            grant = action(client, headers, "mail-approve", {"id": mail_id, "digest": draft["digest"]}).json()["result"]["grant"]
            assert not mail.writes
            sent = action(client, headers, "mail-send", {"id": mail_id, "grant": grant})
            assert sent["status"] == "complete" and mail.writes == ["messages/send"]
            action(client, headers, "mail-send", {"id": mail_id, "grant": grant})
            assert mail.writes == ["messages/send"]
            assert "local-refresh-secret" not in client.get("/api/settings").text
            assert client.get("/api/calendar.ics").content.startswith(b"BEGIN:VCALENDAR")
            action(client, headers, "application-inspect", {"id": uncertain})
            uncertain_digest = client.get("/api/application/" + uncertain).json()["application"]["digest"]
            assert action(client, headers, "application-approve", {"id": uncertain, "digest": uncertain_digest, "operation": "submit"}).status_code == 200
            store.save_profile(store.profile())
            assert client.get("/api/application/" + uncertain).json()["authorization"]["submit"] is False
            action(client, headers, "application-inspect", {"id": uncertain})
            current_digest = client.get("/api/application/" + uncertain).json()["application"]["digest"]
            assert current_digest and current_digest != uncertain_digest
            changed_batch = action(client, headers, "applications-execute", {"operation": "submit", "entries": [{
                "id": uncertain, "digest": uncertain_digest,
            }]})
            assert "changed after the review" in changed_batch["result"][0]["reason"]
            assert len(portal.writes) == 1
            assert action(client, headers, "application-approve", {"id": uncertain, "digest": current_digest, "operation": "submit"}).status_code == 200
            def interrupted(point):
                if point == "after-native-submit":
                    raise RuntimeError("Controlled receipt interruption")

            service.operator.fault = interrupted
            reviewed = {"id": uncertain, "digest": current_digest}
            result = action(client, headers, "application-submit", reviewed)
            assert result["status"] == "needs-reconciliation"
            reconciled = action(client, headers, "application-reconcile", {"id": uncertain})
            assert reconciled["result"]["state"] == State.SUBMISSION_AMBIGUOUS
            action(client, headers, "application-submit", reviewed)
            assert [path for path, _ in portal.writes] == ["/standard/send", "/ambiguous/send"]


@contextmanager
def server(service, *, fixed_port=None):
    bound = socket.socket()
    bound.bind(("127.0.0.1", fixed_port or 0))
    bound.listen()
    port = bound.getsockname()[1]
    token = secrets.token_urlsafe(32)
    app = create_app(service.store, token, services=service, port=port)
    uvicorn_server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False, proxy_headers=False, ws="none"))
    worker = threading.Thread(target=uvicorn_server.run, kwargs={"sockets": [bound]}, daemon=True)
    worker.start()
    try:
        for _ in range(200):
            if uvicorn_server.started:
                break
            if not worker.is_alive():
                pytest.fail("The independent local dashboard failed to start")
            time.sleep(0.05)
        assert uvicorn_server.started
        yield f"http://127.0.0.1:{port}", token
    finally:
        uvicorn_server.should_exit = True
        worker.join(timeout=8)
        bound.close()


def shot(page, name):
    where = os.environ.get("HERMES_NEXUS_SCREENSHOTS")
    if where:
        destination = Path(where)
        destination.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=destination / ("nexus-" + name + ".png"), full_page=True, animations="disabled")


def test_production_dashboard_in_chromium(ledger):
    axon = Axon(ledger.store, resolver=fake_resolve, lookup=fixture_lookup)
    service = NexusServices(ledger.store, axon=axon)
    with server(service) as (site, token), sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        page = browser.new_page(viewport={"width": 1440, "height": 960})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(site)
        expect(page.get_by_role("heading", name="Open your local workspace")).to_be_visible()
        page.goto(site + "/?launch=fixture#open=" + token)
        expect(page.get_by_role("heading", name="Mission Control", exact=True)).to_be_visible()
        expect(page.get_by_role("heading", name="Application queue")).to_be_visible()
        assert "open=" not in page.url
        page.get_by_role("button", name="New intake").click()
        expect(page.get_by_role("heading", name="Universal Intake")).to_be_visible()
        body = f"{PUBLIC}\n\nEmployer: Horizon Research\nRole: Research Intern\nRecruiter: Casey Example\nDM me for details.\nDeadline: 2028-05-02."
        page.get_by_label("Opportunity text or links").fill(body)
        page.get_by_role("button", name="Preview extraction").click()
        expect(page.get_by_role("heading", name="Review batch · 2")).to_be_visible(timeout=12000)
        shot(page, "intake")
        page.get_by_role("button", name="Import reviewed selection").click()
        expect(page.get_by_role("heading", name="Import outcomes")).to_be_visible(timeout=12000)
        assert len(service.applicant.rows()) == 2
        page.get_by_role("navigation").get_by_role("link", name="Opportunities").click()
        page.get_by_label("Route", exact=True).select_option("RECRUITER_OUTREACH")
        expect(page.get_by_role("button", name="Research Intern Horizon Research")).to_be_visible()
        expect(page.get_by_role("button", name="Software Engineer Meridian Lab")).to_have_count(0)
        page.get_by_label("Route", exact=True).select_option("")
        expect(page.get_by_role("button", name="Software Engineer Meridian Lab")).to_be_visible()
        page.keyboard.press("Control+k")
        expect(page.get_by_role("dialog", name="Search HERMES")).to_be_visible()
        page.get_by_label("Search workspaces and records").fill("Meridian")
        page.get_by_role("dialog").get_by_role("button", name="Software Engineer Meridian Lab").first.click()
        expect(page.get_by_role("heading", name="Software Engineer", exact=True)).to_be_visible(timeout=10000)
        page.get_by_role("navigation").get_by_role("link", name="Applications", exact=True).click()
        page.get_by_role("button", name="Software Engineer Meridian Lab").click()
        expect(page.get_by_role("heading", name="Browser operations")).to_be_visible()
        assert page.get_by_role("button", name="Submit externally").count() == 0
        page.get_by_label("Recruitment outcome").select_option("INTERVIEW_REQUESTED")
        page.get_by_label("Owner evidence").fill("Controlled interview request retained in fixture")
        page.get_by_role("button", name="Record recruitment outcome").click()
        expect(page.locator(".status").filter(has_text="Interview requested")).to_be_visible(timeout=10000)
        shot(page, "application")
        page.get_by_role("navigation").get_by_role("link", name="Candidate Intelligence").click()
        page.get_by_label("Import evidence document").set_input_files({"name": "evidence.json", "mimeType": "application/json",
            "buffer": b'{"facts":[{"key":"skills","value":["Python","SQL"]}]}'})
        page.get_by_role("button", name="Extract facts for review").click()
        expect(page.get_by_role("button", name="Verify selected facts")).to_be_disabled(timeout=10000)
        page.get_by_role("checkbox", name="skills · Python, SQL").check()
        page.get_by_role("button", name="Verify selected facts").click()
        expect(page.get_by_text("REV 2", exact=True)).to_be_visible(timeout=10000)
        page.get_by_role("navigation").get_by_role("link", name="Deadlines", exact=True).click()
        page.get_by_role("button", name="Review date").click()
        page.get_by_label("Calendar date", exact=True).fill("2028-05-03")
        page.get_by_label("Evidence for this date").fill("Fictional employer confirmed the date in writing")
        page.get_by_role("button", name="Save reviewed date").click()
        expect(page.get_by_text("Owner evidence · Fictional employer confirmed the date in writing")).to_be_visible()
        sections = ("Interventions", "Communications", "Discovery", "Candidate Intelligence", "Deadlines", "Analytics", "Settings", "System Health")
        for name in sections:
            page.get_by_role("navigation").get_by_role("link", name=name, exact=True).click()
            expect(page.get_by_role("heading", name=name, exact=True)).to_be_visible()
        page.get_by_role("navigation").get_by_role("link", name="Settings").click()
        page.get_by_role("button", name="Activate emergency stop").click()
        page.get_by_role("dialog").get_by_role("button", name="Confirm", exact=True).click()
        expect(page.get_by_role("button", name="Clear emergency stop")).to_be_visible()
        page.get_by_role("button", name="Clear emergency stop").click()
        page.get_by_role("dialog").get_by_role("button", name="Confirm", exact=True).click()
        page.get_by_role("button", name="Generate pairing token").click()
        expect(page.get_by_label("Extension pairing token")).to_be_visible()
        assert len(page.get_by_label("Extension pairing token").input_value()) == 43
        page.get_by_role("navigation").get_by_role("link", name="Mission Control").click()
        expect(page.get_by_role("heading", name="Application queue")).to_be_visible()
        shot(page, "mission-control")
        page.set_viewport_size({"width": 390, "height": 844})
        expect(page.get_by_role("button", name="Toggle navigation")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        shot(page, "mobile")
        page.get_by_role("button", name="Toggle navigation").click()
        page.get_by_role("navigation").get_by_role("link", name="Universal Intake").click()
        expect(page.get_by_role("heading", name="Universal Intake")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        assert errors == []
        browser.close()
