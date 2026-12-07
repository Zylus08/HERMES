import json
from datetime import timedelta
from urllib.parse import urlsplit
from uuid import uuid4

import pytest

from hermes.applicant_ledger import foreign_attempt
from hermes.applicant_policy import BrowserBlocked, BrowserManifest, BrowserPermission, Level
from hermes.applicant_workflow import _artifact
from hermes.cli import dispatch, parser
from hermes.gmail import Gmail
from hermes.hunter import Hunter, Preferences
from hermes.liaison import Contact, Liaison, SendState
from hermes.mock_portal import synthetic_pdf
from hermes.models import Availability, Job, Platform, Role, State, utcnow
from hermes.opportunity_sources import Employer, Response, Source, list_openings
from hermes.resolver import official
from hermes.sentinel import Lifecycle, Target
from hermes.store import Conflict, Store
from m6_evaluation import profile
from m7_api import MailAPI, message
from m8_evaluation import api_response, enterprise, greenhouse, run
from m8_public_service import PublicBoard
from test_m7 import connect_test


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "m8.sqlite3")


def _profile(store):
    resume = store.register_resume("Engineer CV", (Role.SOFTWARE, Role.SYSTEMS), synthetic_pdf("Fictional job application CV"))
    owner = profile({"skills": ["Python", "Rust"], "education.degree": "BSc", "project.0.summary": "Verified Python storage tooling"})
    return store.save_profile(owner.model_copy(update={"revision": 0, "resumes": (resume,)}))


def _greenhouse_job(number, title="Software Engineer", description="Requirements: Python.", availability=Availability.ACTIVE):
    url = f"https://job-boards.greenhouse.io/acme/jobs/{number}"
    key = official(url)[1]
    return Job(platform=Platform.GREENHOUSE, key=key, url=url, apply_url=url, employer="Acme Research", role=title, description=description,
               availability=availability)


def _queue(ledger, owner, job, level=Level.L1, permission=None):
    state = State.CLOSED if job.availability == Availability.CLOSED else State.APPLICATION_PREPARED
    return ledger.add(str(uuid4()), job.key, job.url, permission, level, state, "controlled workflow", _artifact(owner, job, None, job.apply_url or job.url))["id"]


def _html(data):
    return Response(200, "text/html", ('<script type="application/ld+json">' + json.dumps(data) + '</script>').encode())


def test_independent_opportunity_scenarios(store):
    results = run(store)
    assert results["cases"] == results["matched"] == 20, results
    assert results["recommended"] == results["provenance"]
    assert results["confirmed_closed_ranked_active"] == results["hard_ineligible_as_eligible"] == 0


@pytest.mark.parametrize("family", ["lever", "ashby", "smartrecruiters", "workday", "workable", "careers"])
def test_reviewed_source_connectors_and_provenance(family):
    identity = "12345678-aaaa-1111-bbbb-123456789abc"
    options = {
        "lever": ("https://jobs.lever.co/acme", f"https://jobs.lever.co/acme/{identity}"),
        "ashby": ("https://jobs.ashbyhq.com/acme", f"https://jobs.ashbyhq.com/acme/{identity}"),
        "smartrecruiters": ("https://careers.smartrecruiters.com/acme", "https://jobs.smartrecruiters.com/acme/123456-Developer"),
        "workday": ("https://acme.wd3.myworkdayjobs.com/External", "https://acme.wd3.myworkdayjobs.com/External/job/Remote/Developer_R-42"),
        "workable": ("https://apply.workable.com/acme", "https://apply.workable.com/acme/j/ZXYY123"),
        "careers": ("https://acme.example.org/careers", "https://acme.example.org/jobs/developer"),
    }
    base, posting = options[family]
    employer = enterprise(kind=family, url=base)
    calls = []

    def fetch(url):
        calls.append(url)
        if url.endswith("/robots.txt"):
            return Response(200, "text/plain", b"User-agent: *\nAllow: /\n")
        if family == "lever":
            data = [{"id": identity, "hostedUrl": posting, "applyUrl": posting + "/apply", "text": "Software Engineer", "descriptionPlain": "Requirements: Python."}]
        elif family == "ashby":
            data = {"jobs": [{"jobUrl": posting, "applyUrl": posting + "/application", "title": "Software Engineer", "isListed": True,
                              "descriptionPlain": "Requirements: Python.", "publishedAt": "2026-11-30T23:00:00Z", "workplaceType": "Remote"}]}
        elif family == "smartrecruiters":
            row = {"id": "123456", "company": {"identifier": "acme"}, "name": "Software Engineer"}
            data = {**row, "postingUrl": posting, "jobAd": {"sections": {"qualifications": {"title": "Requirements", "text": "Python"}}}} if url.endswith("/123456") else {"content": [row], "totalFound": 1}
        else:
            if url == base:
                return Response(200, "text/html", f'<a href="{posting}">Open role</a>'.encode())
            assert url == posting
            return _html({"@type": "JobPosting", "title": "Software Engineer", "description": "<p>Requirements: Python.</p>", "url": posting,
                          "datePosted": "2026-12-01", "validThrough": "2032-02-01", "jobLocationType": "TELECOMMUTE"})
        return Response(200, "application/json", json.dumps(data).encode())

    feed = list_openings(employer, employer.sources[0], fetch)
    [opening] = feed.openings
    assert opening.job.url == posting and opening.job.availability == Availability.ACTIVE and opening.source_url in calls
    assert "Python" in opening.job.description and opening.employer_id == employer.id
    if family in {"careers", "workday", "workable"}:
        assert not feed.complete and opening.deadline == "2032-02-01"


def test_access_restrictions_and_safe_public_sources(store):
    with pytest.raises(ValueError):
        Source(kind="careers", url="https://127.0.0.1/internal")
    employer = enterprise(kind="careers", url="https://acme.example.org/careers")
    calls = []

    def disallowed(url):
        calls.append(url)
        assert url.endswith("robots.txt")
        return Response(200, "text/plain", b"User-agent: *\nDisallow: /careers\n")

    with_robots = list_openings(employer, employer.sources[0], disallowed)
    assert with_robots.status == "public-source-disallows-crawler" and len(calls) == 1

    def redirect(url):
        assert urlsplit(url).hostname == "boards-api.greenhouse.io"
        return Response(302, location="https://other.example.org/private")

    official_employer = enterprise()
    assert not list_openings(official_employer, official_employer.sources[0], redirect).openings


def test_public_refresh_recovery_and_revokes_stale_applicant_approval(store):
    owner = _profile(store)
    employer = enterprise()
    original = _greenhouse_job(511)
    responses = {"status": 200, "rows": [greenhouse("acme", 511, "Software Engineer", "Python")]}
    calls = []

    def fetch(url):
        calls.append(url)
        return api_response(responses["rows"], responses["status"])

    service = Hunter(store, fetch)
    service.register(employer)
    stamp = utcnow()
    assert service.refresh(employer, now=stamp)["sources"][0]["new"]
    service.watch(employer.id, 30, (Role.SOFTWARE,))
    assert service.refresh_watches(now=stamp + timedelta(minutes=1))[0]["retrieval"]["sources"][0]["state"] == "cached"
    assert len(calls) == 1
    permission = BrowserPermission(id="permission-acme", employer=employer.name, job_id="511", role=Role.SOFTWARE, posting_url=original.url,
        entry_url=original.url, approved_reads=(original.url,), permission_reference="Controlled test reviewed destination",
        reviewed_on=stamp.date(), expires_at=stamp + timedelta(hours=2), operations=frozenset({"inspect", "fill"}))
    ledger = service.ledger
    ledger.register(permission)
    application = _queue(ledger, owner, original, Level.L2, permission)
    manifest = BrowserManifest(permission=permission.id, permission_digest=permission.digest(), key=permission.key, page_url=original.url, destination=original.url,
        revision=owner.revision, resume_id=None, resume_sha256=None, fields=(), hidden=(), unresolved=(), form_digest="fixture", review_text="Reviewed", session_bound=False)
    ledger.save(application, manifest)
    ledger.approve(application, manifest.digest(), submit=False)
    liaison = Liaison(store)
    liaison.register(Contact(id="freshness-recruiter", name="Fictional Recruiter", employer=employer.name, email="team@jobs.example.org",
                             source="Owner-reviewed fixture", verification="owner-provided"))
    offline = liaison.prepare(application, "freshness-recruiter", "recruiter")
    responses.update(status=503)
    assert service.refresh(employer, now=stamp + timedelta(minutes=20))["sources"][0]["state"] == "temporarily-unavailable"
    assert not service.rank(employer, now=stamp + timedelta(minutes=21))["recommendations"]
    assert ledger.get(application)["digest"] == manifest.digest()
    assert service.refresh(employer, now=stamp + timedelta(minutes=22))["sources"][0]["state"] == "backoff"
    changed_posting = greenhouse("acme", 511, "Software Engineer", "At least 8 years of experience")
    changed_posting["absolute_url"] = "https://boards.greenhouse.io/acme/jobs/511"
    responses.update(status=200, rows=[changed_posting, greenhouse("acme", 512, "Systems Engineer", "Rust")])
    delta = service.refresh(employer, now=stamp + timedelta(minutes=51))["sources"][0]
    assert len(delta["changed"]) == len(delta["new"]) == 1
    assert ledger.get(application)["digest"] is None and not ledger.review(application)["manifest"]
    assert ledger.get(application)["level"] == Level.L1 and ledger.get(application)["permission"] is None
    assert liaison.review(offline["manifest"]["id"], "offline")["state"] == SendState.CANCELLED
    with pytest.raises(BrowserBlocked):
        ledger.approve(application, manifest.digest(), submit=False)
    with store.connect() as db:
        assert not db.execute("SELECT 1 FROM applicant_grants WHERE app=?", (application,)).fetchone()
    refreshed = ledger.review(application)["checklist"]
    assert "8 years" in refreshed["posting"]["description"] and refreshed["posting"]["apply_url"] == changed_posting["absolute_url"]
    responses["rows"] = []
    assert len(service.refresh(employer, now=stamp + timedelta(minutes=70))["sources"][0]["closed"]) == 2
    assert ledger.get(application)["state"] == State.CLOSED
    assert not service.rank(employer, now=stamp + timedelta(minutes=71))["recommendations"]


def test_employer_scope_preferences_and_historical_duplicates(store):
    owner = _profile(store)
    rows = [greenhouse("acme", 722, "Software Engineer", "Python"), greenhouse("acme", 723, "Software Engineer", "Rust"),
            greenhouse("acme", 724, "Systems Engineer", "Rust")]
    first, second = enterprise(), enterprise("acme-europe", "Acme Research", parent="acme")
    first = first.model_copy(update={"sources": (*first.sources, Source(kind="careers", url=first.careers))})

    def fetch(url):
        if url.endswith("robots.txt"):
            return Response(200, "text/plain", b"User-agent: *\nAllow: /\n")
        if url == first.careers:
            return _html({"@type": "JobPosting", "title": "Software Engineer", "description": "Requirements: Rust.",
                          "url": "https://boards.greenhouse.io/acme/jobs/723?utm_medium=shared"})
        if "/new-team/" in url:
            return api_response([greenhouse("new-team", 1, "Software Engineer", "Python")])
        return api_response(rows if "/acme/" in url else [])

    service = Hunter(store, fetch=fetch)
    service.register(first)
    service.register(second)
    assert service.company("Acme Research")["outcome"] == "ambiguous-employer"
    assert "related_employers" not in service.company("acme")
    assert service.company("acme", include_related=True)["related_employers"][0]["relationship"] == "subsidiary"
    app = _queue(service.ledger, owner, _greenhouse_job(722))
    service.ledger.manual(app, "Fictional owner report", "REF-722")
    result = service.rank(first, preferences=Preferences(roles=(Role.SOFTWARE,), locations=("Dublin",)))
    [suggested] = result["recommendations"]
    assert suggested["opportunity"]["posting_id"] == "723" and suggested["possible_duplicates"] and suggested["preference_matches"]
    assert "https://boards.greenhouse.io/acme/jobs/723" in suggested["opportunity"]["aliases"]
    assert suggested["fit"]["recommended_resume"] and len(result["excluded"]) == 2
    assert {item["reason"] for item in result["excluded"]} == {"prior-application-admission", "role preference"}
    url = "https://job-boards.greenhouse.io/new-team/jobs/2"
    original = _greenhouse_job(2, availability=Availability.CLOSED).model_copy(
        update={"url": url, "apply_url": url, "key": official(url)[1], "employer": "New Team"})
    fallback = service.alternatives(_queue(service.ledger, owner, original))
    assert len(fallback["recommendations"]) == 1
    inferred, _ = service.resolve(fallback["employer"])
    assert inferred.identity_basis == "official-board-only" and not inferred.recruiting_domains


def test_integrated_opportunity_discovery_communication_and_lifecycle(store, tmp_path):
    owner = _profile(store)
    reviewed = enterprise()
    records = [greenhouse("acme", 701, "Software Engineer", "Python"), greenhouse("acme", 701, "Software Engineer", "Python"),
               greenhouse("acme", 702, "Systems Engineer", "Rust"), greenhouse("acme", 703, "AI Engineer", "PhD")]
    with PublicBoard(records) as public:
        _integrated_workflow(store, tmp_path, owner, reviewed, public)
        assert len(public.requests) == 1


def _integrated_workflow(store, tmp_path, owner, reviewed, public):
    service = Hunter(store, fetch=public.fetch)
    service.register(reviewed)
    service.register(enterprise("acme-other", "Acme Research"))
    ledger = service.ledger
    original = _greenhouse_job(700, availability=Availability.CLOSED)
    closed = _queue(ledger, owner, original)
    ineligible = _queue(ledger, owner, _greenhouse_job(704, description="Requirements: PhD."))
    active = _queue(ledger, owner, _greenhouse_job(701))
    handoff = _queue(ledger, owner, _greenhouse_job(705, description="Requirements: Go language."))
    email_job = _greenhouse_job(706, description="Requirements: Python. Apply by email to team@jobs.example.org.")
    email_app = _queue(ledger, owner, email_job)
    assert service.alternatives(active, only_alternatives=False)["prepared"][0]["intelligence"]["eligibility"] == "SATISFIED"
    alternatives = service.alternatives(closed)
    assert len(alternatives["recommendations"]) == 2
    assert service.alternatives(ineligible)["eligibility"] == "NOT_SATISFIED"
    assert service.alternatives(handoff)["outcome"] == "manual-handoff" and ledger.get(handoff)["state"] != State.CLOSED
    assert service.company("Acme Research")["outcome"] == "ambiguous-employer"
    assert service.alternatives(email_app)["email_application"]["recipient"] == "team@jobs.example.org"
    suggestion = next(row for row in alternatives["recommendations"] if row["opportunity"]["posting_id"] == "702")
    new = service.prepare(suggestion["opportunity"]["id"])
    assert ledger.review(new["id"])["checklist"]["resume"]["roles"] == ["software-engineering", "systems-engineering"]
    liaison = Liaison(store)
    liaison.register(Contact(id="acme-recruiter", name="Rory Recruiter", employer="Acme Research", email="team@jobs.example.org",
                             source="Owner-reviewed organization recruitment page", verification="owner-provided"))
    with MailAPI() as api:
        connect_test(store, api, "read", "send")
        gmail = Gmail(store, transport=api.transport)
        email = dispatch(parser().parse_args(["discover", "email-draft", email_app, "--contact", "acme-recruiter"]), store)
        outreach = liaison.prepare(active, "acme-recruiter", "recruiter")
        assert email["manifest"]["attachments"] and any(row.get("fact_ids") for row in outreach["provenance"])
        identity = email["manifest"]["id"]
        grant = liaison.approve(gmail, {identity: email["digest"]})
        sent = liaison.send(gmail, identity, grant)
        assert sent["state"] == SendState.SENT_VERIFIED and len(api.writes) == 1
        with store.connect() as db:
            assert foreign_attempt(db, "mail_attempts", "different-id", (email_job.url + "?utm_campaign=tracking",))
        api.messages = {key: value for key, value in (
            ("in1", message("in1", "t1", "Application confirmation for Software Engineer", "Application ID: 706.")),
            ("in2", message("in2", "t1", "Technical assessment for Software Engineer", "Application ID: 706.\nAssessment due 2030-02-06 at 13:00 UTC.")),
            ("in3", message("in3", "t1", "Interview invitation for Software Engineer", "Application ID: 706.\nInterview on 2030-02-08 at 15:30 UTC.")),
            ("in4", message("in4", "t2", "Application was unsuccessful", "Application ID: 701.")),
            ("in5", message("in5", "t3", "Personal order receipt", "Receipt for your order.")),
            ("in6", message("in6", "t4", "Application received", "Thank you for applying.")),
        )}
        for index, mail in enumerate(api.messages.values()):
            mail["internalDate"] = str(int((utcnow() + timedelta(seconds=index + 1)).timestamp() * 1000))
        api.initial = list(api.messages)
        assert liaison.sentinel.sync(gmail, pages=1)["state"] == "more-pages"
        restarted = Liaison(Store(store.path))
        assert restarted.sentinel.sync(gmail, pages=5)["state"] == "complete"
        inbox = {row["classification"]["message_id"]: row for row in restarted.sentinel.messages(gmail.connection.account)}
        assert len(inbox) == 5 and inbox["in6"]["association"]["review"]
        assert restarted.sentinel.lifecycle(email_app)["current"] == Lifecycle.INTERVIEW_SCHEDULED
        assert restarted.sentinel.lifecycle(active)["current"] == Lifecycle.REJECTED
        deadlines = restarted.sentinel.export_ics(gmail.connection.account, tmp_path / "integration-deadlines.ics")
        assert deadlines["entries"] == 2
        with pytest.raises(Conflict):
            restarted.send(gmail, identity, grant)
        result = {"scope": "independent localhost Gmail and public board services with fictional records", "active": "prepared", "closed": len(alternatives["recommendations"]),
                  "ineligible": "explained and redirected to alternatives", "restricted": "manual handoff", "duplicate": "coalesced exact posting",
                  "employer_ambiguity": "requires review", "email_application": sent["state"], "recruiter_outreach": "review-only draft",
                  "confirmation": inbox["in1"]["classification"]["category"], "assessment": inbox["in2"]["classification"]["category"],
                  "interview": restarted.sentinel.lifecycle(email_app)["current"], "rejection": restarted.sentinel.lifecycle(active)["current"],
                  "unrelated_mail": "discarded", "ambiguous_association": "review", "calendar_items": deadlines["entries"], "local_email_transfers": len(api.sent),
                  "external_mail_transfers": 0, "restart": "resumed pagination without duplication"}
        print(json.dumps(result, indent=2))
