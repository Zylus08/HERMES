"""AXON contract, safety and offline source evidence."""

import base64
import io
import json
import os
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from hermes.axon import Axon, Review, SourceInput, protected_resolution
from hermes.axon_capture import ORIGIN, mount_capture, pair, revoke
from hermes.axon_extract import Kind, Route, extract_opportunities
from hermes.axon_social import read_post
from hermes.models import Availability, Job, utcnow
from hermes.resolver import HTTPResult
from hermes.security import UnsafeURL
from hermes.store import Conflict, Store

DATA = Path(__file__).parent / "data/m9_patterns.json"


def evaluate_patterns():
    dataset = json.loads(DATA.read_text(encoding="utf-8"))
    results = []
    for group in dataset["groups"]:
        board = group["id"]
        context = {**group, "application": f"https://jobs.lever.co/{board}/20000000-0000-0000-0000-000000000001",
                   "second": f"https://jobs.lever.co/{board}/20000000-0000-0000-0000-000000000002",
                   "address": f"careers@{board}.example", "careers": f"https://{board}.example/careers"}
        for case in dataset["scenarios"]:
            text = case["text"].format(**context)
            plans = extract_opportunities(text, utcnow())
            actual = {"route": [item.route for item in plans], "links": [list(item.links) for item in plans],
                      "employers": [item.employer for item in plans], "roles": [item.role for item in plans],
                      "contacts": [contact for item in plans for contact in item.contacts]}
            expected = {}
            for field in actual.keys() & case.keys():
                expected[field] = [[link.format(**context) for link in values] if isinstance(values, list)
                                   else values.format(**context) for values in case[field]]
            excerpts = all(text[e.start:e.end] == e.quote for plan in plans for e in plan.evidence)
            results.append({"group": board, "holdout": group["held_back"], "case": case["id"],
                            "kind": case["kind"], "expected": expected, "actual": actual,
                            "evidence_matches": excerpts, "escalated": any(plan.review for plan in plans)})
    return results


def test_frozen_extraction_evaluation():
    results = evaluate_patterns()
    assert len(results) == 100 and sum(result["holdout"] for result in results) == 40
    failures = [result for result in results if result["expected"] != {key: result["actual"][key] for key in result["expected"]}
                or not result["evidence_matches"]]
    assert failures == []


@pytest.fixture
def axon(tmp_path):
    def lookup(platform, target):
        from hermes.resolver import official

        return Job(platform=platform, key=official(target)[1], url=target, employer="Fictional Employer", role="Engineer",
                   description="Requirements: Python.", availability=Availability.ACTIVE)

    return Axon(Store(tmp_path / "axon.sqlite3"), lookup=lookup)


def test_source_provenance_corrections_and_batch_dedup(axon):
    app = "https://job-boards.greenhouse.io/fictional/jobs/321"
    another = "https://jobs.lever.co/fictional/352fa091-2fc9-47ee-ba28-5fb28eb7b339"
    first = axon.stage(SourceInput(kind=Kind.LINKEDIN, source_url="https://www.linkedin.com/posts/fictional-123",
                                  text=f"Employer: Fictional Employer\nRole: Engineer\nApply: {app}\nApply: {another}"))
    duplicate_source = axon.stage(SourceInput(kind=Kind.LINKEDIN, source_url="https://www.linkedin.com/posts/fictional-123",
                                             text=f"Employer: Fictional Employer\nRole: Engineer\nApply: {app}\nApply: {another}"))
    assert duplicate_source == first
    opportunity = first["opportunities"][0]["proposal"]
    with pytest.raises(Conflict):
        axon.commit([Review(id=opportunity["id"], link="https://evil.example/apply")])
    assert axon.ledger.rows() == []
    reviewed = axon.commit([Review(id=opportunity["id"], link=app)])["items"][0]
    another_source = axon.stage(SourceInput(text=app + "?utm_medium=share"))
    repeated = axon.commit([Review(id=another_source["opportunities"][0]["proposal"]["id"])])["items"][0]
    assert repeated["application"] == reviewed["application"] and repeated["reviewed"]["result"] == "duplicate"
    assert len(axon.ledger.rows()) == 1
    assert axon.original(first["source"]["id"])[0]["original_sha256"] == first["source"]["original_sha256"]


def test_html_resolution_and_redirect_to_social_blocked():
    landing = "https://employer.example/opening"
    official = "https://job-boards.greenhouse.io/fictional/jobs/321"
    visited = []

    def fetch(url):
        visited.append(url)
        return HTTPResult(200, "text/html", f'<a href="{official}">Apply</a>'.encode())

    assert protected_resolution(landing, fetch).official_url == official
    assert visited == [landing]
    assert protected_resolution(landing, lambda url: HTTPResult(
        200, "text/html", f'<div hidden><a href="{official}">Apply</a></div>'.encode()
    )).official_url is None
    with pytest.raises(UnsafeURL):
        protected_resolution(landing, lambda url: HTTPResult(302, location="https://www.linkedin.com/posts/fictional"))
    with pytest.raises(UnsafeURL):
        protected_resolution(landing, lambda url: HTTPResult(302, location="https://127.0.0.1/private"))


def test_email_referral_and_packaged_formats(axon):
    rows = [{"employer": "Fictional Lab", "role": "Data Engineer", "instructions": "Email your application to careers@lab.example", "recruiter": "Taylor Example"},
            {"employer": "Fictional Org", "role": "Research Engineer", "referral": "Ask me for a referral"}]
    payload = json.dumps(rows).encode()
    result = axon.stage(SourceInput(kind=Kind.DOCUMENT, filename="opportunities.json", data=base64.b64encode(payload).decode()))
    assert [row["proposal"]["route"] for row in result["opportunities"]] == [Route.EMAIL, Route.REFERRAL]
    assert axon.original(result["source"]["id"])[1] == payload
    saved = axon.commit([Review(id=row["proposal"]["id"]) for row in result["opportunities"]])
    assert len({row["application"] for row in saved["items"]}) == 2
    assert all(not row["url"] and row["level"] == "L0" for row in axon.ledger.rows())


def test_capture_is_write_only_and_revocable(axon):
    app = FastAPI()
    mount_capture(app, axon)
    client = TestClient(app, base_url="http://127.0.0.1:8765")
    entry = pair(axon.store)
    headers = {"Origin": ORIGIN, "X-Hermes-Pairing": entry["token"]}
    data = {"source_url": "https://x.com/example/status/123", "text": "Company: Fictional Lab\nRole: Research Intern"}
    assert client.get("/capture", headers=headers).status_code == 405
    assert client.get("/api/overview", headers=headers).status_code == 404
    assert client.post("/capture", headers={**headers, "Origin": "https://attacker.example"}, json=data).status_code == 403
    assert client.post("/capture", headers={**headers, "Host": "other.example:8765"}, json=data).status_code == 403
    ok = client.post("/capture", headers=headers, json=data)
    assert ok.status_code == 200 and set(ok.json()) == {"source", "opportunities", "status"}
    assert axon.source(ok.json()["source"])["source"]["provenance"] == "browser-owner-selection"
    revoke(axon.store)
    assert client.post("/capture", headers=headers, json=data).status_code == 403


def test_official_x_read_is_explicit_and_provenanced(axon, monkeypatch):
    monkeypatch.delenv("HERMES_X_BEARER_TOKEN", raising=False)
    with pytest.raises(ValueError, match="app-only"):
        read_post(axon, "https://x.com/example/status/123")
    monkeypatch.setenv("HERMES_X_BEARER_TOKEN", "fictional-test-token")
    calls = []

    def fetch(post, token):
        calls.append((post, token))
        return {"data": {"id": post, "text": "Employer: Fictional Lab\nRole: Research Intern\nDM me for details."}}

    result = read_post(axon, "https://x.com/example/status/123", fetch=fetch)
    assert calls == [("123", "fictional-test-token")]
    assert result["source"]["provenance"] == "official-x-public-post"
    assert result["opportunities"][0]["proposal"]["route"] == Route.OUTREACH


def test_mixed_batch_isolates_routes_and_role_evidence(axon):
    from hermes.mock_portal import synthetic_pdf
    from hermes.models import Role
    from m6_evaluation import profile

    resume = axon.store.register_resume("Fictional CV", (Role.SOFTWARE,), synthetic_pdf("Fictional applicant"))
    owner = profile({"skills": ["Python"], "education.degree": "BSc"})
    axon.store.save_profile(owner.model_copy(update={"revision": 0, "resumes": (resume,)}))
    greenhouse = "https://job-boards.greenhouse.io/fictional/jobs/321"
    lever = "https://jobs.lever.co/fictional/352fa091-2fc9-47ee-ba28-5fb28eb7b339"
    ashby = "https://jobs.ashbyhq.com/fictional/ba274232-2f6b-4cca-8d40-1a472ad407be"
    workday = "https://fictional.wd5.myworkdayjobs.com/External/job/West/Engineer_R-321"
    linkedin = "https://www.linkedin.com/posts/example-123"
    x_post = "https://x.com/example/status/246"
    resolver_calls = []

    def fetch(url):
        resolver_calls.append(url)
        if url == workday:
            return HTTPResult(200, "text/html", b'<script type="application/ld+json">{"@type":"JobPosting","title":"Software Engineer"}</script>')
        return HTTPResult(200, "text/html", b"<p>No application link</p>")

    axon.resolver = lambda link: protected_resolution(link, fetch)
    entries = [
        (SourceInput(text=f"{greenhouse}\n{lever}\n{ashby}"), [Route.DIRECT] * 3),
        (SourceInput(text=workday), [Route.DIRECT]),
        (SourceInput(kind=Kind.LINKEDIN, source_url=linkedin, text=f"Company: Fictional Employer\nRole: Engineer\nApply: {greenhouse}"), [Route.DIRECT]),
        (SourceInput(kind=Kind.LINKEDIN, source_url=linkedin, text="Company: Fictional Employer\nRole: Software Engineer\nDM me for details."), [Route.OUTREACH]),
        (SourceInput(kind=Kind.X, source_url=x_post, text=f"Company: Fictional Employer\nRole: Engineer\nApply: {lever}"), [Route.DIRECT]),
        (SourceInput(kind=Kind.X, source_url=x_post, text="Company: Fictional Employer\nRole: Software Engineer\nEmail your application to jobs@fictional.example"), [Route.EMAIL]),
        (SourceInput(text="Company: Fictional Lab\nRole: Engineer I\nRequirements: Rust\n\nRole: Engineer II\nRequirements: Python"), [Route.REVIEW, Route.REVIEW]),
        (SourceInput(text="Role: Engineer\nApplications closed."), [Route.CLOSED]),
        (SourceInput(text="Role: Engineer\nNot eligible to apply"), [Route.INELIGIBLE]),
        (SourceInput(text=f"{greenhouse}?utm_source=campaign"), [Route.DIRECT]),
        (SourceInput(text=f"Role: Engineer\nApply: {greenhouse}\nApply: {lever}"), [Route.REVIEW]),
        (SourceInput(text="Role: Engineer\nApply: https://127.0.0.1/secret"), [Route.SUSPICIOUS]),
        (SourceInput(text="https://unknown.example/open"), [Route.DIRECT]),
        (SourceInput(text=x_post), [Route.HANDOFF]),
        (SourceInput(text=linkedin), [Route.HANDOFF]),
    ]
    reviews, staged = [], []
    for entry, expected in entries:
        received = axon.stage(entry)["opportunities"]
        assert [item["proposal"]["route"] for item in received] == expected
        staged.extend(received)
        reviews.extend(Review(id=item["proposal"]["id"]) for item in received)
    result = axon.commit(reviews)
    assert len(result["items"]) == 18
    assert len({item["batch"] for item in result["items"]}) == 1
    assert sum(item["reviewed"]["result"] == "duplicate" for item in result["items"]) == 3
    assert resolver_calls == [workday, "https://unknown.example/open"]
    assert "Rust" not in staged[9]["proposal"]["summary"]
    assert all(row["state"] != "SUBMISSION_VERIFIED" for row in axon.ledger.rows())
    draft = axon.outreach(staged[5]["proposal"]["id"])
    assert draft["url"] == linkedin and draft["mode"] == "platform-handoff"
    with pytest.raises(Conflict):
        axon.outreach(staged[7]["proposal"]["id"], address="unreviewed@fictional.example")
    email = axon.outreach(staged[7]["proposal"]["id"], address="jobs@fictional.example")
    assert email["manifest"]["scope"] == "DRAFT_ONLY"


@pytest.mark.skipif(os.name != "nt", reason="Windows OCR language pack needed")
def test_actual_windows_ocr_and_owner_transcription(axon):
    image = Image.new("RGB", (1100, 275), color="white")
    font = ImageFont.truetype(str(Path(os.environ["SystemRoot"]) / "Fonts/arial.ttf"), 45)
    draw = ImageDraw.Draw(image)
    for line, text in enumerate(("Employer: Fictional Research", "Role: Systems Engineer", "Location: Dublin")):
        draw.text((35, 27 + line * 78), text, fill="black", font=font)
    raw = io.BytesIO()
    image.save(raw, format="PNG")
    payload = base64.b64encode(raw.getvalue()).decode()
    result = axon.stage(SourceInput(kind=Kind.SCREENSHOT, filename="screenshot.png", data=payload))
    assert result["source"]["provenance"] == "windows-ocr", result["source"]["provenance"]
    assert result["source"]["regions"]
    assert result["opportunities"][0]["proposal"]["role"] == "Systems Engineer"
    manual = axon.stage(SourceInput(kind=Kind.SCREENSHOT, filename="screenshot.png", data=payload, text="Role: Owner transcription"))
    assert manual["source"]["provenance"] == "owner-transcription"
    assert result["source"]["original_sha256"] == manual["source"]["original_sha256"]
