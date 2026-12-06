from datetime import timedelta
from pathlib import Path

import pytest

from hermes.applicant_browser import NativeOperator
from hermes.applicant_ledger import ApplicantLedger
from hermes.applicant_packet import packet
from hermes.applicant_policy import BrowserBlocked, BrowserPermission
from hermes.applicant_workflow import intake
from hermes.classification import Resolver
from hermes.mock_portal import synthetic_pdf
from hermes.models import Availability, CandidateProfile, Fact, Job, Role, State, utcnow
from hermes.perception import Control
from hermes.portal_catalog import recognize
from hermes.resolver import HTTPResult, resolve
from hermes.store import Store
from m5_portal import ComplexPortal
from m47_portal import ORIGIN


DOCUMENT = synthetic_pdf("Fixture professional CV")


@pytest.mark.parametrize(("url", "family", "identity"), [
    ("https://example.wd1.myworkdayjobs.com/en-US/External/job/Boston/Analyst_R-104/apply", "workday", "R-104"),
    ("https://job-boards.greenhouse.io/example/jobs/123", "greenhouse", "123"),
    ("https://jobs.lever.co/example/12345678-abcd-1234-aaaa-123456789abc", "lever", "12345678-abcd-1234-aaaa-123456789abc"),
    ("https://jobs.ashbyhq.com/example/12345678-abcd-1234-aaaa-123456789abc/application", "ashby", "12345678-abcd-1234-aaaa-123456789abc"),
    ("https://docs.google.com/forms/d/e/example678/viewform", "google-forms", "example678"),
    ("https://jobs.smartrecruiters.com/Example/123-four", "smartrecruiters", "123"),
    ("https://apply.workable.com/example/j/X78J/apply", "workable", "X78J"),
    ("https://jobs-example.icims.com/jobs/433/engineer/job", "icims", "433"),
    ("https://career5.successfactors.eu/career?jobId=770", "successfactors", "770"),
    ("https://example.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/253", "oracle-recruiting", "253"),
    ("https://example.taleo.net/careersection/2/jobdetail.ftl?job=ENG4", "taleo", "ENG4"),
    ("https://example.eightfold.ai/careers?pid=103", "eightfold", "103"),
    ("https://myworkdayjobs.com.invalid/job/role_TEST", "generic", None),
])
def test_public_url_families_without_permitting_transfers(url, family, identity):
    portal = recognize(url)
    assert portal.family == family
    assert portal.identity.rsplit("/", 1)[-1].rsplit(":", 1)[-1] == identity if identity else portal.identity is None


@pytest.fixture
def established(tmp_path):
    ledger, permission = complex_applicant(Store(tmp_path / "applicant.sqlite3"))
    app = intake(ledger, [permission.posting_url])["applications"][0]["id"]
    return ledger, permission, app


def complex_applicant(store):
    ledger = ApplicantLedger(store)
    values = {"name": "Taylor Example", "email": "taylor@example.invalid", "address.0.street": "12 Example Way",
              "address.0.country": "USA", "address.0.region": "CA", "employment.0.company": "Example Systems",
              "employment.0.start": "2022-07-09", "employment.1.company": "Archive Lab", "education.0.school": "Example University",
              "education.0.degree": "BSc", "education.0.gpa": "3.72/4.0", "education.1.school": "Example College",
              "skills": ("Python", "Rust"), "certification.0.name": "Example Certificate", "address.city": "Oakland", "availability.start": "2027-01-11"}
    facts = tuple(Fact(key=k, value=v, source="independent test applicant record", verified=True, verified_at=utcnow()) for k, v in values.items())
    resume = ledger.store.register_resume("Systems CV", (Role.SYSTEMS,), DOCUMENT)
    ledger.store.save_profile(CandidateProfile(facts=facts, resumes=(resume,)))
    urls = tuple(f"{ORIGIN}/complex/{path}" for path in ("start", "owner", "form"))
    permission = BrowserPermission(id="permit-complex", employer="Example Systems", job_id="complex", role=Role.SYSTEMS,
                                   posting_url=urls[0], entry_url=urls[0], approved_reads=urls, auth_reads=(urls[1],),
                                   permission_reference="Independent Workday-style localhost workflow", reviewed_on=utcnow().date(),
                                   expires_at=utcnow() + timedelta(hours=1), operations=frozenset({"inspect", "fill", "submit", "session", "auth"}),
                                   receipt_id="receipt", receipt_prefix="COMPLEX-", cookie_names=("owner_session",))
    ledger.register(permission)
    return ledger, permission


def _owner(page):
    page.get_by_role("link", name="Sign in", exact=True).click()
    return True


@pytest.mark.parametrize("ambiguous", [False, True])
def test_workday_style_application_checkpoints_recovery_and_receipt(established, ambiguous):
    ledger, permission, app = established
    with ComplexPortal(DOCUMENT, ambiguous=ambiguous) as portal:
        unattended = NativeOperator(ledger, transport=portal.transport, visible=False)
        owner = NativeOperator(ledger, transport=portal.transport, visible=False, owner=_owner)
        for checkpoint in ("account-creation", "email-verification"):
            portal.checkpoint = checkpoint
            result = unattended.work(app=app)[0]
            assert result["checkpoint"]["stage"] == checkpoint
            assert result["state"] == State.HUMAN_INPUT_REQUIRED
        portal.checkpoint = None
        assert unattended.work(app=app)[0]["checkpoint"]["stage"] == "authentication"
        draft = owner.work(app=app)[0]
        assert draft["state"] == State.APPROVAL_REQUIRED, ledger.review(app)["manifest"]["unresolved"] if draft["digest"] else draft
        assert not portal.writes and ledger.session(app, permission)
        assert ledger.session(app, permission.model_copy(update={"id": "other-employer"})) is None
        manifest = ledger.review(app)["manifest"]
        assert [section["index"] for section in manifest["sections"] if section["category"] == "education"] == [1, 2]
        assert manifest["stages"][-1] == "review"
        assert not manifest["unresolved"]
        assert unattended.work(app=app, stage="submit")[0]["state"] == State.APPROVAL_REQUIRED
        assert not portal.writes
        ledger.approve(app, draft["digest"], submit=False)
        filled = unattended.work(app=app, stage="fill")[0]
        assert filled["state"] == State.FORM_COMPLETED, filled
        assert not portal.writes
        if not ambiguous:
            portal.checkpoint = "session-expired"
            assert unattended.work(app=app)[0]["checkpoint"]["stage"] == "session-expired"
            assert ledger.session(app, permission) is None
            portal.checkpoint = None
            draft = owner.work(app=app)[0]
            assert draft["state"] == State.APPROVAL_REQUIRED
        ledger.approve(app, draft["digest"], submit=True)
        outcome = unattended.work(app=app, stage="submit")[0]
        expected = State.SUBMISSION_AMBIGUOUS if ambiguous else State.SUBMISSION_VERIFIED
        assert outcome["state"] == expected, outcome
        assert portal.valid and [item[0] for item in portal.writes] == ["/complex/submit"]
        assert unattended.work(app=app, stage="submit")[0]["state"] == expected and len(portal.writes) == 1


def test_voluntary_question_is_an_owner_checkpoint(established):
    ledger, _, app = established
    with ComplexPortal(DOCUMENT, voluntary=True) as portal:
        portal.checkpoint = None
        operator = NativeOperator(ledger, transport=portal.transport, visible=False, owner=_owner)
        result = operator.work(app=app)[0]
        assert result["state"] == State.HUMAN_INPUT_REQUIRED
        assert not portal.writes
        assert packet(ledger, app, "json")["sensitive_review"] == ["Disclosures"]


def test_public_recognized_listing_and_private_packet(established, tmp_path):
    ledger, _, _ = established
    role = "https://apply.workable.com/example/j/ABCDEFG/"
    response = HTTPResult(200, "text/html", b'''<script type="application/ld+json">{"@type":"JobPosting","title":"SRE",
       "hiringOrganization":{"name":"Example & Friends"},"description":"<p>Rust systems.</p><script>secret()</script>"}</script>'''.replace(b"secret()</script>", b"secret()<\\/script>"))
    def public(url):
        return resolve(url, fetch=lambda _: response)

    queued = intake(ledger, [role, role + "apply"], role=Role.SYSTEMS, resolver=public)["applications"]
    assert queued[0]["level"] == "L1" and queued[1]["result"] == "duplicate"
    app = queued[0]["id"]
    assert packet(ledger, app, "json")["role"] == "SRE"
    assert "Rust systems." in packet(ledger, app, "text") and "secret()" not in packet(ledger, app, "text")
    output = tmp_path / "packet.html"
    packet(ledger, app, "html", output)
    assert "Example &amp; Friends" in output.read_text(encoding="utf-8")
    with pytest.raises(BrowserBlocked):
        packet(ledger, app, "json", Path("private-packet.json"))


def test_normalization_requires_lossless_dates_and_grade_scales(established):
    ledger, permission, _ = established
    profile = ledger.store.profile()
    phone = Fact(key="phone", value="+91 9000000000", source="independent owner record", verified=True, verified_at=utcnow())
    profile = profile.model_copy(update={"facts": (*profile.facts, phone)})
    job = Job(platform="tenant-static", key=permission.key, url=permission.posting_url, employer="Example Systems", role="Systems engineer",
              availability=Availability.UNKNOWN)
    engine = Resolver(profile, job)
    field = Control(id="gpa", name="grade", label="GPA", kind="number", legend="Education 1", context="10-point scale", required=True,
                    visible=True, enabled=True, locator_strategy="form-control-name")
    assert engine.resolve(field).answer is None
    assert engine.resolve(field.model_copy(update={"context": "4-point scale"})).answer.value == "3.72"
    field = field.model_copy(update={"id": "phone", "name": "phone", "kind": "tel", "label": "Phone", "context": "", "legend": ""})
    assert engine.resolve(field).answer.value == "+91 9000000000"
    assert engine.resolve(field.model_copy(update={"context": "Use E.164"})).answer.value == "+919000000000"
