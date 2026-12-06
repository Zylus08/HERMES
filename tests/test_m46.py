from datetime import timedelta
from email.parser import BytesParser
from email.policy import default as email_policy
from uuid import UUID

import pytest

from hermes.cli import dispatch, parser
from hermes.fixtures_m4 import seed_m4_profile
from hermes.live import LiveEngine
from hermes.live_contract import Binding, Capability, LiveBlocked, OwnerPolicy, Scope
from hermes.live_ledger import LiveLedger
from hermes.mock_portal import synthetic_pdf
from hermes.models import CandidateProfile, Category, Fact, Requirement, Role, State, utcnow
from hermes.onboarding import readiness_report, setup
from hermes.privacy import delete_owner_data, inspect_log, prune, redact, retention
from hermes.provider import ProviderConfig
from hermes.provider_setup import config_for, configure, probe_provider
from hermes.resolver import HTTPResult, request_public, resolve, sanitize
from hermes.security import RemoteUnavailable, UnsafeURL, sha256
from hermes.store import Store


ORIGIN = "https://careers.permissioned-contract.example"
DOCUMENT = synthetic_pdf("Fictional operational contract candidate")


def _cap(job="job-a"):
    return Capability(id=job, employer="Fictional tenant contract", job_id=job, role=Role.SOFTWARE, title=f"Software Engineer {job}",
                      domains=("careers.permissioned-contract.example",), listing_url=f"{ORIGIN}/{job}",
                      form_url=f"{ORIGIN}/{job}/apply?locale=en", submit_url=f"{ORIGIN}/{job}/submit?locale=en",
                      permission_reference="Synthetic test fixture permission record", permitted_workflow="Credentialless static multipart application",
                      operations=frozenset({Scope.LIVE_READ_ONLY, Scope.LIVE_PREPARE, Scope.LIVE_SUPERVISED_SUBMIT, Scope.LIVE_BATCH_AUTHORIZED}),
                      restrictions=("Unit test transport with zero network egress",), permission_verified_on=utcnow().date(),
                      expires_at=utcnow() + timedelta(hours=1), receipt_element_id="reference", receipt_prefix="TENANT-",
                      controls=(Binding(name="job_id", kind="hidden", static_value=job), Binding(name="candidate", label="Full name", kind="text"),
                                Binding(name="email", label="Email address", kind="email"), Binding(name="cv", label="Résumé", kind="file")),
                      requirements=(Requirement(key="skills", expected="Python", group="skill", operation="includes", required=True),))


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "operational.sqlite3")


def _owner(store):
    values = {"name": "Avery Contract-Only", "email": "contract-test@example.invalid", "skills": ("Python",)}
    facts = tuple(Fact(key=key, value=value, source="local test only", verified=True, verified_at=utcnow()) for key, value in values.items())
    resume = store.register_resume("Contract test résumé", (Role.SOFTWARE,), DOCUMENT)
    return store.save_profile(CandidateProfile(facts=facts, resumes=(resume,)))


class ContractTransport:
    """An independent synthetic response and multipart oracle. It never opens a socket."""

    def __init__(self, *caps):
        self.caps = caps
        self.posted = []
        self.changed = False
        self.autosave = False
        self.cross_origin = False
        self.fail_during = False
        self.ambiguous = False
        self.redirect_post = False
        self.declaration = ""

    def __call__(self, method, url, *, body=None, media=None):
        for cap in self.caps:
            if url not in (cap.listing_url, cap.form_url, cap.submit_url):
                continue
            if method == "POST":
                assert url == cap.submit_url and media and body
                self.posted.append(url)
                if self.fail_during:
                    raise RemoteUnavailable("Injected lost response")
                packet = BytesParser(policy=email_policy).parsebytes(f"Content-Type: {media}\r\n\r\n".encode() + body)
                fields = {part.get_param("name", header="content-disposition"): part.get_payload(decode=True) for part in packet.iter_parts()}
                assert fields == {"job_id": cap.job_id.encode(), "candidate": b"Avery Contract-Only",
                                  "email": b"contract-test@example.invalid", "cv": DOCUMENT}
                if self.redirect_post:
                    return HTTPResult(307, location="https://other-person.example/unsafe")
                if self.ambiguous:
                    return HTTPResult(200, "text/html", b"<h1>Application received?</h1>")
                return HTTPResult(201, "text/html", (f'<output id="reference" data-job-id="{cap.job_id}">TENANT-ABCD123456</output>').encode())
            assert method == "GET" and body is None and media is None, "No applicant data may appear on a GET"
            if url == cap.listing_url:
                return HTTPResult(200, "text/html", f'<main data-job-id="{cap.job_id}" data-job-status="open"><h1>{cap.title}</h1></main>'.encode())
            target = "https://other-person.example/unsafe" if self.cross_origin else cap.submit_url
            title = "Unapproved tenant title" if self.changed else cap.title
            active = '<script>addEventListener("change", autosave)</script>' if self.autosave else ""
            html = f'''<main data-job-id="{cap.job_id}"><h1>{title}</h1>{active}<p>{self.declaration}</p>
                <form method="post" enctype="multipart/form-data" action="{target}">
                <input name="job_id" type="hidden" value="{cap.job_id}">
                <label for="a">Full name</label><input id="a" name="candidate" required>
                <label for="b">Email address</label><input id="b" name="email" type="email" required>
                <label for="c">Résumé</label><input id="c" name="cv" type="file" required accept=".pdf">
                <button type="submit">Apply</button></form></main>'''
            return HTTPResult(200, "text/html", html.encode())
        pytest.fail("Unexpected live request destination")


def _queued(store, scope=Scope.LIVE_SUPERVISED_SUBMIT):
    cap = _cap()
    ledger = LiveLedger(store)
    ledger.register(cap)
    row = ledger.enqueue([cap.listing_url], scope)[0]
    return cap, ledger, row["id"]


def test_credentialless_resolution_preserves_functional_query_and_canonical_alias():
    job = "https://job-boards.greenhouse.io/synthetic/jobs/410"
    first = "https://mail-outreach.example/redirect?jobId=410&utm_campaign=test&next=https%3A%2F%2Fcompany.example%2Fjob"
    second = "https://company.example/employer/?locale=en&ref=campus"
    visits = []

    def fetch(url):
        visits.append(url)
        if "mail-outreach" in url:
            return HTTPResult(302, location=second)
        return HTTPResult(200, "text/html", f'<a href="{job}?gh_src=campus&amp;locale=en">Apply</a>'.encode())

    result = resolve(first, fetch)
    assert result.official_url == job + "?locale=en" and result.canonical_key == "greenhouse:global:synthetic:410"
    assert visits == ["https://mail-outreach.example/redirect?jobId=410&next=https%3A%2F%2Fcompany.example%2Fjob", second]
    embed = resolve("https://boards.greenhouse.io/embed/job_app?for=synthetic&token=410")
    assert embed.canonical_key == result.canonical_key and embed.page_type == "application"
    assert resolve("https://example.company/job", lambda _: HTTPResult(410)).state == "EXPIRED"
    assert resolve("https://example.company/job", lambda _: HTTPResult(401)).state == "AUTHENTICATION_REQUIRED"


@pytest.mark.parametrize("target", ["https://127.0.0.1/", "https://example.com/?access_token=abcd", "file:///etc/passwd",
                                    "https://person:secret@company.example/job", "https://mock.hermes.invalid/a",
                                    "https://company.example/a?apiKey=123", "https://company.example/a?email=x%40test.com",
                                    "https://company.example/a?next=https%253A%252F%252Flogin.example%252F%253FssoTicket%253Dprivate"])
def test_redirect_revalidation_blocks_malicious_destinations(target):
    calls = []

    def fetch(url):
        calls.append(url)
        return HTTPResult(302, location=target)

    with pytest.raises(UnsafeURL):
        resolve("https://redirects.company.example/r", fetch)
    assert calls == ["https://redirects.company.example/r"]


def test_redirect_loop_and_private_dns_blocked(monkeypatch):
    start = "https://redirects.company.example/r"
    with pytest.raises(UnsafeURL, match="loop"):
        resolve(start, lambda _: HTTPResult(302, location=start))
    monkeypatch.setattr("socket.getaddrinfo", lambda *args, **kwargs: [(0, 0, 0, "", ("192.168.5.4", 443))])
    with pytest.raises(UnsafeURL, match="disallowed"):
        request_public("GET", start)


def test_owner_setup_reviews_two_variants_and_screening_without_synthetic_namespace(store, tmp_path):
    first, second = tmp_path / "one.pdf", tmp_path / "two.pdf"
    first.write_bytes(synthetic_pdf("Name: Avery Contract-Only"))
    second.write_bytes(synthetic_pdf("Skills: Python, SQL"))
    entries = iter(["6,7", str(first), "v", "6", "Software", str(second), "u", "7", "Systems", "",
                    "", "contract-test@example.invalid", "Avery", "", "", "Bengaluru", "2027-01-11", "internship", "reviewed by owner",
                    "Can you relocate to Bengaluru for a six-month internship?", "Yes", "location.preference", "relocation",
                    "Bengaluru six-month internship", "", "y", "", "SUPERVISED", "y"])
    report = setup(store, lambda _: next(entries), lambda _: None)
    assert report["saved"] and len(report["registered_documents"]) == 2
    assert report["reviewed_screening_answers"] == 1
    assert "skills" in {claim["key"] for claim in report["unverified_facts"]}
    assert not report["missing_mandatory_basics"] and not store.profile().synthetic and not store.profile(synthetic=True).revision
    assert {row["role"] for row in report["by_role"] if row["profile_ready"]} == {Role.SOFTWARE, Role.SYSTEMS}
    assert "contract-test@example.invalid" not in str(readiness_report(store))


def test_live_scope_profile_and_owner_grant_are_distinct(store):
    cap = _cap()
    ledger = LiveLedger(store)
    assert ledger.enqueue([cap.listing_url], Scope.LIVE_PREPARE)[0]["result"] == "blocked"
    seed_m4_profile(store)
    cap, ledger, app = _queued(store)
    transport = ContractTransport(cap)
    task = LiveEngine(ledger, transport)
    assert task.run(app=app)[0]["state"] == State.HUMAN_INPUT_REQUIRED
    assert not transport.posted
    _owner(store)
    [prepared] = task.run(app=app)
    assert prepared["state"] == State.APPROVAL_REQUIRED and ledger.review(app).resume_sha256 == sha256(DOCUMENT)
    [blocked] = task.run(app=app, submit=True)
    assert blocked["state"] == State.APPROVAL_REQUIRED and not transport.posted
    with pytest.raises(LiveBlocked, match="reviewed manifest"):
        ledger.approve(app, "wrong")
    ledger.approve(app, prepared["manifest"])
    [result] = task.run(app=app, submit=True)
    assert result["state"] == State.SUBMISSION_VERIFIED and result["evidence"]["reference"] == "TENANT-ABCD123456"
    assert "Avery" not in str(result)
    assert ledger.enqueue([cap.form_url], Scope.LIVE_SUPERVISED_SUBMIT)[0]["result"] == "duplicate"
    assert task.run(app=app, submit=True)[0]["state"] == State.SUBMISSION_VERIFIED and len(transport.posted) == 1


@pytest.mark.parametrize("mutation", ["changed", "autosave", "cross_origin"])
def test_drift_autosave_and_cross_origin_abort_before_transfer(store, mutation):
    _owner(store)
    cap, ledger, app = _queued(store)
    fixture = ContractTransport(cap)
    task = LiveEngine(ledger, fixture)
    prepared = task.run(app=app)[0]
    ledger.approve(app, prepared["manifest"])
    setattr(fixture, mutation, True)
    assert task.run(app=app, submit=True)[0]["state"] == State.BLOCKED
    assert not fixture.posted
    setattr(fixture, mutation, False)
    task.run(app=app)
    assert task.run(app=app, submit=True)[0]["state"] == State.APPROVAL_REQUIRED
    assert not fixture.posted


def test_changed_form_copy_revokes_the_review_even_if_controls_are_unchanged(store):
    _owner(store)
    cap, ledger, app = _queued(store)
    fixture = ContractTransport(cap)
    task = LiveEngine(ledger, fixture)
    initial = task.run(app=app)[0]["manifest"]
    ledger.approve(app, initial)
    fixture.declaration = "New material conditions from the tenant"
    updated = task.run(app=app, submit=True)[0]
    assert updated["state"] == State.APPROVAL_REQUIRED and updated["manifest"] != initial and not fixture.posted
    fixture.declaration = ""
    task.run(app=app)
    assert task.run(app=app, submit=True)[0]["state"] == State.APPROVAL_REQUIRED and not fixture.posted


@pytest.mark.parametrize("cut", ["before-admission", "after-admission", "after-response", "during", "missing-reference", "redirect"])
def test_live_interruption_preserves_at_most_once_admission(store, cut):
    _owner(store)
    cap, ledger, app = _queued(store)
    fixture = ContractTransport(cap)

    def fault(point):
        if point == cut:
            raise RuntimeError("simulated abrupt stop")

    task = LiveEngine(ledger, fixture, fault=fault)
    ledger.approve(app, task.run(app=app)[0]["manifest"])
    if cut in {"before-admission", "after-admission", "after-response"}:
        with pytest.raises(RuntimeError, match="abrupt"):
            task.run(app=app, submit=True)
    else:
        fixture.fail_during = cut == "during"
        fixture.ambiguous = cut == "missing-reference"
        fixture.redirect_post = cut == "redirect"
        task.run(app=app, submit=True)
    fixture.fail_during = fixture.ambiguous = fixture.redirect_post = False
    [result] = LiveEngine(ledger, fixture).run(app=app, submit=True)
    if cut == "before-admission":
        assert result["state"] == State.SUBMISSION_VERIFIED and len(fixture.posted) == 1
    else:
        assert result["state"] == (State.SUBMITTED_UNVERIFIED if cut == "missing-reference" else State.SUBMISSION_AMBIGUOUS)
        assert len(fixture.posted) == (0 if cut == "after-admission" else 1)


def test_standing_batch_scope_revocation_and_unresolved_peer(store):
    owner = _owner(store)
    one, two, three = _cap("job-a"), _cap("job-b"), _cap("job-c")
    ledger = LiveLedger(store)
    for cap in (one, two, three):
        ledger.register(cap)
    intake = ledger.enqueue([cap.listing_url for cap in (one, two, three)], Scope.LIVE_BATCH_AUTHORIZED)
    batch = intake[0]["batch"]
    fixture = ContractTransport(one, two, three)
    task = LiveEngine(ledger, fixture)
    prepared = task.run(batch=batch)
    policy = OwnerPolicy(batch=UUID(batch), destinations=frozenset(cap.submit_url for cap in (one, two, three)),
                         roles=frozenset({Role.SOFTWARE}), candidate_revision=owner.revision, resumes=frozenset({owner.resumes[0].id}),
                         categories=frozenset({Category.FACTUAL}), minimum_score=85, max_count=1,
                         expires_at=utcnow() + timedelta(minutes=10), allow_submission=True, allow_data_transfer=True)
    digests = {row["id"]: row["manifest"] for row in prepared}
    first = ledger.approve_batch(policy, digests)["grant"]
    ledger.revoke_grant(first)
    assert all(row["state"] == State.APPROVAL_REQUIRED for row in task.run(batch=batch, submit=True))
    assert not fixture.posted
    ledger.approve_batch(policy, digests)
    ledger.fail(intake[0]["id"], State.HUMAN_INPUT_REQUIRED, "local test unresolved value")
    outcomes = task.run(batch=batch, submit=True)
    assert [row["state"] for row in outcomes] == [State.HUMAN_INPUT_REQUIRED, State.SUBMISSION_VERIFIED, State.APPROVAL_REQUIRED]
    assert fixture.posted == [two.submit_url]


def test_profile_revision_revocation_and_retention_controls(store, tmp_path):
    owner = _owner(store)
    cap, ledger, app = _queued(store)
    fixture = ContractTransport(cap)
    task = LiveEngine(ledger, fixture)
    old = task.run(app=app)[0]["manifest"]
    ledger.approve(app, old)
    store.save_profile(owner)
    result = task.run(app=app, submit=True)[0]
    assert result["state"] == State.APPROVAL_REQUIRED and result["manifest"] != old and not fixture.posted
    ledger.approve(app, result["manifest"])
    store.stop(True)
    assert task.run(app=app, submit=True)[0]["state"] == State.APPROVAL_REQUIRED and not fixture.posted
    store.stop(False)
    assert retention(store, 1)["live_receipt_days"] == 1
    assert task.run(app=app, submit=True)[0]["state"] == State.SUBMISSION_VERIFIED
    with store.connect(write=True) as db:
        db.execute("UPDATE live_attempts SET evidence_expires=?", ((utcnow() - timedelta(seconds=10)).isoformat(),))
    assert prune(store)["expired_live_evidence"] == 1
    assert ledger.report(app)["evidence"] is None
    assert delete_owner_data(store)["duplicate_tombstones_kept"] and not store.profile().revision
    assert ledger.enqueue([cap.listing_url], Scope.LIVE_SUPERVISED_SUBMIT)[0]["result"] == "duplicate"
    sensitive = "Authorization: Bearer fixturePrivateValue123 Token=auth-secret test@example.invalid"
    email_log = tmp_path / "debug.log"
    email_log.write_text(sensitive)
    assert inspect_log(email_log)["authorization"] == 1
    assert "PrivateValue" not in redact(sensitive) and "@example" not in redact(sensitive)


def test_provider_config_and_cli_operational_dispatch_without_network(store):
    configure(store, lambda _: "offline")
    assert config_for(store).provider == "offline"
    checked = probe_provider(config_for(store))
    assert checked["state"] == "TYPED_RESPONSE" and checked["local_context_guard"] and not checked["candidate_data_transmitted"]
    with pytest.raises(ValueError, match="official OpenAI origin"):
        ProviderConfig(provider="openai-compatible", base_url="https://llm.tenant.example/v1", model="test",
                       api_key_env="OPENAI_API_KEY", allow_remote_labels=True)
    assert sanitize("https://site.example/job?locale=en&source=jobid&utm_source=feed") == "https://site.example/job?locale=en&source=jobid"
    result = dispatch(parser().parse_args(["profile-readiness"]), store)
    assert result["missing_mandatory_basics"] == ["email", "name"]
