"""One supervised product walkthrough using 18 distinct fictional intake inputs."""

import io
import json
import os
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import expect, sync_playwright

from hermes.applicant_browser import NativeOperator
from hermes.axon import Axon, protected_resolution
from hermes.axon_extract import Route
from hermes.gmail import Gmail
from hermes.hunter import Hunter
from hermes.models import State
from hermes.nexus_services import NexusServices
from hermes.resolver import HTTPResult
from m47_portal import Portal
from m7_api import MailAPI
from m8_evaluation import api_response, enterprise, greenhouse
from test_m10 import PUBLIC, fixture_lookup, server, shot
from test_m47 import DOCUMENT, approved, ledger
from test_m7 import connect_test

LEVER = "https://jobs.lever.co/fictional/352fa091-2fc9-47ee-ba28-5fb28eb7b339"
ASHBY = "https://jobs.ashbyhq.com/fictional/ba274232-2f6b-4cca-8d40-1a472ad407be"
WORKDAY = "https://fictional.wd5.myworkdayjobs.com/External/job/West/Engineer_R-321"
LINKEDIN = "https://www.linkedin.com/posts/fictional-123"
X = "https://x.com/fictional/status/246"


def raster():
    image = Image.new("RGB", (1100, 210), "white")
    font = ImageFont.truetype(str(Path(os.environ["SystemRoot"]) / "Fonts/arial.ttf"), 43)
    draw = ImageDraw.Draw(image)
    draw.text((45, 25), "Employer: Fictional Imaging", font=font, fill="black")
    draw.text((45, 105), "Role: Imaging Engineer", font=font, fill="black")
    payload = io.BytesIO()
    image.save(payload, format="PNG")
    return payload.getvalue()


def test_one_controlled_dashboard_walkthrough(ledger):
    unknown, uncertain = approved("unknown"), approved("ambiguous")
    ledger.register(unknown)
    ledger.register(uncertain)
    records = [
        {"apply_url": PUBLIC},
        {"apply_url": LEVER},
        {"apply_url": ASHBY},
        {"apply_url": WORKDAY},
        {"source_url": LINKEDIN, "text": "Employer: Meridian Lab\nRole: Software Engineer\nApply: " + PUBLIC},
        {"source_url": LINKEDIN, "text": "Employer: Meridian Lab\nRole: Research Engineer\nDM me for details."},
        {"source_url": X, "text": "Employer: Meridian Lab\nRole: Software Engineer\nApply: " + LEVER},
        {"source_url": X, "text": "Employer: Meridian Lab\nRole: Software Engineer\nEmail your application to team@jobs.example.org"},
        {"text": "Employer: Meridian Lab\n\nRole: Systems Engineer\nRequirements: Rust\n\nRole: Data Engineer\nRequirements: SQL"},
        {"text": "Employer: Meridian Lab\nRole: Closed Research opening\nApplications closed."},
        {"text": "Employer: Horizon Research\nRole: Ineligible opening\nNot eligible to apply."},
        {"apply_url": PUBLIC + "?utm_source=repeat"},
        {"text": "Employer: Meridian Lab or Horizon Research\nRole: Ambiguous employer opening"},
        {"text": "Employer: Other Lab\nRole: Suspicious opening\nApply: https://127.0.0.1/private"},
        {"text": "Employer: Meridian Lab\nRole: Unknown eligibility opening"},
        {"text": "Role: Screening job\nApply: " + unknown.entry_url},
        {"text": "Role: Uncertain receipt opening\nApply: " + uncertain.entry_url},
    ]
    assert len(records) + 1 == 18

    def public_read(url):
        assert url == WORKDAY
        return HTTPResult(200, "text/html", b'<script type="application/ld+json">{"@type":"JobPosting",'
                          b'"title":"Workday Systems Engineer","description":"<p>Requirements: Python</p>",'
                          b'"hiringOrganization":{"name":"Meridian Lab"}}</script>')

    axon = Axon(ledger.store, resolver=lambda url: protected_resolution(url, public_read), lookup=fixture_lookup)
    hunter = Hunter(ledger.store, fetch=lambda url: api_response([greenhouse("fictional", 501, "Platform Software Engineer", "Python")]))
    hunter.register(enterprise("fictional", "Meridian Lab"))
    with Portal(DOCUMENT) as portal, MailAPI() as mail, sync_playwright() as chromium:
        connect_test(ledger.store, mail, "read", "draft", "send")
        service = NexusServices(ledger.store, axon=axon, hunter=hunter, mail_client=lambda: Gmail(ledger.store, transport=mail.transport),
                                operator=NativeOperator(ledger, transport=portal.transport, visible=False))
        browser = chromium.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
        page = browser.new_page(viewport={"width": 1440, "height": 960})
        page.set_default_timeout(9000)

        def navigate(section):
            page.locator("nav").get_by_role("link", name=section, exact=True).click()
            expect(page.get_by_role("heading", name=section, exact=True)).to_be_visible()

        def open_detail(section, identity, heading):
            page.evaluate("(route) => { location.hash = route; }", section + "/" + identity)
            expect(page.get_by_role("heading", name=heading, exact=True)).to_be_visible()

        with server(service) as (site, token):
            page.goto(site + "/#open=" + token)
            navigate("Universal Intake")
            upload = page.get_by_label("Drop or choose a document")
            upload.set_input_files({"name": "18-inputs.json", "mimeType": "application/json", "buffer": json.dumps(records).encode()})
            page.get_by_role("button", name="Preview extraction").click()
            expect(page.get_by_role("heading", name="Review batch · 18")).to_be_visible(timeout=12000)
            upload.set_input_files({"name": "recruitment.png", "mimeType": "image/png", "buffer": raster()})
            page.get_by_role("button", name="Preview extraction").click()
            expect(page.get_by_role("heading", name="Review batch · 19")).to_be_visible(timeout=18000)
            page.locator(".review-row").filter(has_text="Keep Ambiguous employer opening").get_by_label("Employer", exact=True).fill("Horizon Research")
            page.get_by_role("button", name="Import reviewed selection").click()
            expect(page.get_by_role("heading", name="Import outcomes")).to_be_visible(timeout=21000)

            items = axon.list(limit=100)["items"]
            assert len(items) == 19 and len({row["batch"] for row in items}) == 1
            assert sum(row["reviewed"]["result"] == "duplicate" for row in items) == 3
            assert not portal.writes and not mail.writes
            assert any(row["reviewed"]["role"] == "Workday Systems Engineer" for row in items)
            image_row = next(row for row in items if row["proposal"]["role"] == "Imaging Engineer")
            assert axon.source(image_row["source"])["source"]["provenance"] == "windows-ocr"
            assert any(row["reviewed"]["route"] == Route.SUSPICIOUS and row["application"] is None for row in items)
            assert any(row["reviewed"]["route"] == Route.INELIGIBLE and row["application"] is None for row in items)
            assert any(row["reviewed"]["route"] == Route.CLOSED and row["application"] is None for row in items)
            assert next(row for row in items if row["proposal"]["role"] == "Ambiguous employer opening")["reviewed"]["employer"] == "Horizon Research"
            workday = next(row for row in items if row["reviewed"]["role"] == "Workday Systems Engineer")
            open_detail("applications", workday["application"], "Workday Systems Engineer")
            expect(page.get_by_role("link", name="Open manual handoff")).to_have_attribute("href", WORKDAY)

            outreach = next(row for row in items if row["reviewed"]["route"] == Route.OUTREACH)
            open_detail("opportunities", outreach["proposal"]["id"], "Research Engineer")
            page.get_by_role("button", name="Prepare platform message").click()
            expect(page.get_by_label("Copyable outreach draft")).to_have_value(re.compile("applying"))
            expect(page.get_by_role("link", name="Open post to contact the author")).to_have_attribute("href", LINKEDIN)

            email = next(row for row in items if row["reviewed"]["route"] == Route.EMAIL)
            open_detail("opportunities", email["proposal"]["id"], "Software Engineer")
            page.get_by_label("Reviewed recipient").select_option("team@jobs.example.org")
            page.get_by_role("button", name="Prepare exact email draft").click()
            expect(page.get_by_text("Completed.", exact=True).or_(page.get_by_role("alert"))).to_be_visible()
            assert page.get_by_role("alert").count() == 0, page.locator('[role="alert"]').all_text_contents()
            page.get_by_role("button", name="Review exact email draft").click()
            expect(page.get_by_role("heading", name="Exact message review", exact=True)).to_be_visible()
            expect(page.get_by_text("team@jobs.example.org", exact=True)).to_be_visible()
            page.get_by_role("button", name="Review send approval").click()
            page.get_by_role("button", name="Approve exact message").click()
            page.get_by_role("button", name="Send reviewed email").click()
            page.get_by_role("button", name="Confirm external email send").click()
            expect(page.get_by_text("Sent verified", exact=True)).to_be_visible(timeout=12000)
            page.get_by_role("button", name="Reconcile with Gmail").click()
            expect(page.get_by_text("Completed.", exact=True)).to_be_visible()
            assert mail.writes == ["messages/send"]

            navigate("Discovery")
            page.get_by_label("Employer", exact=False).filter(visible=True).first.select_option("fictional")
            page.get_by_role("button", name="Discover openings").click()
            expect(page.get_by_text("Platform Software Engineer", exact=True)).to_be_visible(timeout=12000)

            by_url = {row["url"]: row for row in ledger.rows()}
            screening_id = by_url[unknown.entry_url]["id"]
            prepare_id = by_url[uncertain.entry_url]["id"]
            open_detail("applications", screening_id, "Screening job")
            page.get_by_role("button", name="Inspect application form").click()
            expect(page.locator(".status").filter(has_text="Human input required")).to_be_visible(timeout=15000)
            navigate("Interventions")
            question = page.locator("li").filter(has_text="Hospitality committee code")
            question.get_by_role("button", name="Review", exact=True).click()
            page.get_by_label("Decision").select_option("never")
            page.get_by_role("button", name="Record scoped decision").click()
            expect(page.get_by_role("dialog", name="Review screening question")).to_have_count(0)

            open_detail("applications", prepare_id, "Uncertain receipt opening")
            page.get_by_role("button", name="Inspect application form").click()
            expect(page.get_by_role("button", name="Review submission approval")).to_be_visible(timeout=15000)
            page.get_by_role("button", name="Review submission approval").click()
            page.get_by_role("button", name="Approve exact submit").click()
            page.get_by_role("button", name="Submit externally").click()
            page.get_by_role("button", name="Confirm external application submission").click()
            expect(page.locator(".status").filter(has_text="Submitted unverified").first).to_be_visible(timeout=15000)
            page.get_by_role("button", name="Check recorded submission evidence").click()
            expect(page.get_by_text("Completed.", exact=True)).to_be_visible()
            assert ledger.get(prepare_id)["state"] == State.SUBMITTED_UNVERIFIED and len(portal.writes) == 1
            for outcome, state, evidence in (
                ("ASSESSMENT_PENDING", "Assessment pending", "Fictional coding assessment invitation"),
                ("INTERVIEW_REQUESTED", "Interview requested", "Fictional interview invitation"),
            ):
                page.get_by_label("Recruitment outcome").select_option(outcome)
                page.get_by_label("Owner evidence").fill(evidence)
                page.get_by_role("button", name="Record recruitment outcome").click()
                expect(page.locator(".status").filter(has_text=state)).to_be_visible()
            assert service.views.metrics()["metrics"]["assessments"] == 1
            assert service.views.metrics()["metrics"]["interviews"] == 1

            navigate("Analytics")
            expect(page.get_by_role("heading", name="Execution", exact=True)).to_be_visible()
            navigate("Mission Control")
            expect(page.get_by_role("heading", name="Application queue", exact=True)).to_be_visible()
            shot(page, "mixed-workflow")

        with server(service) as (site, token):
            page.goto(site + "/#open=" + token)
            expect(page.get_by_role("heading", name="Mission Control", exact=True)).to_be_visible()
            expect(page.get_by_role("heading", name="Application queue", exact=True)).to_be_visible()
            assert len(portal.writes) == len(mail.writes) == 1
            assert len(axon.list(limit=100)["items"]) == 19
        browser.close()
