import os
from datetime import timedelta

import pytest

from hermes.applicant_browser import NativeOperator
from hermes.applicant_ledger import ApplicantLedger, foreign_attempt
from hermes.applicant_policy import BrowserBlocked, BrowserPermission, Level
from hermes.applicant_workflow import export_resume, intake
from hermes.cli import dispatch, parser
from hermes.mock_portal import QUESTION, synthetic_pdf
from hermes.models import CandidateProfile, Category, Fact, Role, ScreeningAnswer, State, utcnow
from hermes.resolver import Resolution
from hermes.provider import ProviderConfig
from hermes.provider_setup import probe_provider
from hermes.privacy import delete_owner_data
from hermes.store import Store
from m47_portal import ORIGIN, Portal


DOCUMENT = synthetic_pdf("Independent applicant fixture PDF")


def approved(scenario, *, submit=True):
    actions = {"inspect", "fill"} | ({"submit"} if submit else set())
    auth = scenario == "auth"
    if auth:
        actions |= {"session", "auth"}
    urls = tuple(f"{ORIGIN}/{scenario}/{page}" for page in ("start", "step", "review"))
    authentication = (f"{ORIGIN}/auth/owner",) if auth else ()
    return BrowserPermission(id=f"permit-{scenario}", employer="Independent applicant fixture", job_id=scenario,
                             role=Role.SOFTWARE, posting_url=urls[0], entry_url=urls[0], approved_reads=(*urls, *authentication),
                             permission_reference="Independent localhost browser test protocol", reviewed_on=utcnow().date(),
                             expires_at=utcnow() + timedelta(hours=1), operations=frozenset(actions), receipt_id="confirmation",
                             receipt_prefix="BROWSER-", auth_reads=authentication, cookie_names=("owner_session",) if auth else ())


@pytest.fixture
def ledger(tmp_path):
    store = Store(tmp_path / "browser-operator.sqlite3")
    resume = store.register_resume("Independent fictional role résumé", (Role.SOFTWARE,), DOCUMENT)
    values = {"name": "Avery Browser", "email": "avery-browser@example.invalid", "address.city": "Bengaluru", "availability.start": "2027-01-11"}
    facts = tuple(Fact(key=key, value=value, source="isolated test", verified=True, verified_at=utcnow()) for key, value in values.items())
    answer = ScreeningAnswer(question=QUESTION, answer="Yes", facts=(facts[2].id,), category=Category.RELOCATION,
                             context="Six-month internship in Bengaluru", verified_at=utcnow())
    store.save_profile(CandidateProfile(facts=facts, resumes=(resume,), answers=(answer,)))
    return ApplicantLedger(store)


def test_independent_dynamic_browser_submission(ledger):
    permission = approved("standard")
    ledger.register(permission)
    queued = intake(ledger, [permission.posting_url])["applications"][0]
    assert queued["level"] == Level.L3
    app = queued["id"]
    with Portal(DOCUMENT) as portal:
        visible = os.environ.get("HERMES_M47_SHOW_FIXTURE") == "1"
        run = NativeOperator(ledger, transport=portal.transport, visible=visible, hold=1 if visible else 0)
        [draft] = run.work(app=app)
        assert draft["state"] == State.APPROVAL_REQUIRED, draft
        assert [path for path, _ in portal.reads] == ["/standard/start", "/standard/step", "/standard/review"]
        assert not portal.writes
        [blocked] = run.work(app=app, stage="submit")
        assert blocked["state"] == State.APPROVAL_REQUIRED and not portal.writes
        ledger.approve(app, draft["digest"], submit=True)
        [verified] = run.work(app=app, stage="submit")
        assert verified["state"] == State.SUBMISSION_VERIFIED, verified
        assert verified["evidence"]["reference"] == "BROWSER-ABCD123456"
        assert [path for path, _ in portal.writes] == ["/standard/send"]
        assert all("unapproved" not in path for path, _ in portal.reads)
        assert run.work(app=app, stage="submit")[0]["state"] == State.SUBMISSION_VERIFIED and len(portal.writes) == 1


def test_mixed_capabilities_preserve_local_data_and_advance_unblocked_peer(ledger, tmp_path):
    browser_only, eligible, unresolved = approved("fillonly", submit=False), approved("standard"), approved("unknown")
    for item in (browser_only, eligible, unresolved):
        ledger.register(item)
    handoff = "https://public-job.example/space/role"
    expired = "https://public-job.example/space/closed"

    def public(url):
        return Resolution(url=url, canonical_key=url, page_type="landing", state="EXPIRED" if url == expired else "UNSUPPORTED", reason="contract-test")

    queued = intake(ledger, [unresolved.entry_url, browser_only.entry_url, eligible.entry_url, handoff, expired],
                    role=Role.SOFTWARE, resolver=public)
    batch = queued["batch"]
    unknown, fill, submit, manual, closed = [item["id"] for item in queued["applications"]]
    assert [entry["level"] for entry in queued["applications"]] == [Level.L3, Level.L2, Level.L3, Level.L1, Level.L0]
    checklist = ledger.review(manual)["checklist"]
    assert checklist["resume"] and checklist["handoff_url"] == handoff and checklist["facts"]
    assert ledger.get(closed)["state"] == State.CLOSED
    target = tmp_path / "owner-pdf.pdf"
    export_resume(ledger, manual, target)
    assert target.read_bytes() == DOCUMENT
    ledger.manual(manual, "Owner confirmation", "MANUAL-TEST123")
    assert ledger.report(manual)["owner_evidence"]["state"] == "OWNER_REPORTED"
    assert ledger.get(manual)["state"] != State.SUBMISSION_VERIFIED
    with ledger.store.connect() as db:
        assert foreign_attempt(db, "browser_attempts", handoff, (handoff,))
    with Portal(DOCUMENT) as portal:
        operation = NativeOperator(ledger, transport=portal.transport, visible=False)
        first = {item["id"]: item for item in operation.work(batch=batch)}
        assert first[unknown]["state"] == State.HUMAN_INPUT_REQUIRED
        ledger.approve(fill, first[fill]["digest"], submit=False)
        ledger.approve(submit, first[submit]["digest"], submit=True)
        assert operation.work(app=fill, stage="fill")[0]["state"] == State.FORM_COMPLETED
        assert not portal.writes
        rows = {item["id"]: item for item in operation.work(batch=batch, stage="submit")}
        assert rows[submit]["state"] == State.SUBMISSION_VERIFIED
        assert rows[unknown]["state"] in {State.HUMAN_INPUT_REQUIRED, State.BLOCKED, State.APPROVAL_REQUIRED}
        assert [path for path, _ in portal.writes] == ["/standard/send"]


def test_owner_session_is_reused_expires_and_can_be_revoked(ledger):
    permission = approved("auth")
    ledger.register(permission)
    app = intake(ledger, [permission.entry_url])["applications"][0]["id"]
    with Portal(DOCUMENT) as portal:
        unattended = NativeOperator(ledger, transport=portal.transport, visible=False)
        assert unattended.work(app=app)[0]["state"] == State.HUMAN_INPUT_REQUIRED
        calls = []

        def owner(page):
            calls.append(page.url)
            page.get_by_role("link", name="Complete fixture sign-in").click()
            return True

        foreground = NativeOperator(ledger, transport=portal.transport, visible=False, owner=owner)
        prepared = foreground.work(app=app)[0]
        assert prepared["state"] == State.APPROVAL_REQUIRED, prepared
        assert len(calls) == 1 and ledger.session(app, permission)
        assert unattended.work(app=app)[0]["state"] == State.APPROVAL_REQUIRED
        assert not portal.writes
        assert "verified" not in str(ledger.report(app))
        portal.expired = True
        assert unattended.work(app=app)[0]["state"] == State.HUMAN_INPUT_REQUIRED
        ledger.revoke_session(app)
        assert ledger.session(app, permission) is None


@pytest.mark.parametrize("scenario", ["cross", "redirect", "override", "tamper"])
def test_network_and_submit_edges_fail_closed(ledger, scenario):
    permission = approved(scenario)
    ledger.register(permission)
    app = intake(ledger, [permission.entry_url])["applications"][0]["id"]
    with Portal(DOCUMENT) as portal:
        operation = NativeOperator(ledger, transport=portal.transport, visible=False)
        res = operation.work(app=app)[0]
        if scenario == "tamper":
            assert res["state"] == State.APPROVAL_REQUIRED
            ledger.approve(app, res["digest"], submit=True)
            res = operation.work(app=app, stage="submit")[0]
        assert res["state"] == State.BLOCKED, res
        assert not portal.writes and "attempt" not in res


@pytest.mark.parametrize("scenario", ["ambiguous", "crash"])
def test_missing_receipt_and_browser_interruption_do_not_resubmit(ledger, scenario):
    permission = approved(scenario)
    ledger.register(permission)
    app = intake(ledger, [permission.entry_url])["applications"][0]["id"]
    with Portal(DOCUMENT) as portal:
        def fault(point):
            if scenario == "crash" and point == "after-native-submit":
                raise RuntimeError("interrupted after browser request")

        operation = NativeOperator(ledger, transport=portal.transport, visible=False, fault=fault)
        prepared = operation.work(app=app)[0]
        ledger.approve(app, prepared["digest"], submit=True)
        if scenario == "crash":
            with pytest.raises(RuntimeError, match="interrupted after browser request"):
                operation.work(app=app, stage="submit")
        else:
            operation.work(app=app, stage="submit")
        [result] = NativeOperator(ledger, transport=portal.transport, visible=False).work(app=app, stage="submit")
        assert result["state"] == (State.SUBMISSION_AMBIGUOUS if scenario == "crash" else State.SUBMITTED_UNVERIFIED)
        assert len(portal.writes) == 1


def test_manifest_drift_emergency_stop_and_private_cleanup(ledger):
    permission = approved("standard")
    ledger.register(permission)
    app = intake(ledger, [permission.entry_url])["applications"][0]["id"]
    with Portal(DOCUMENT) as portal:
        operation = NativeOperator(ledger, transport=portal.transport, visible=False)
        draft = operation.work(app=app)[0]
        ledger.approve(app, draft["digest"], submit=True)
        portal.changed = True
        changed = operation.work(app=app, stage="submit")[0]
        assert changed["digest"] != draft["digest"] and not portal.writes
        with pytest.raises(BrowserBlocked):
            ledger.approve(app, draft["digest"], submit=True)
        ledger.approve(app, changed["digest"], submit=True)
        ledger.store.stop(True)
        operation.work(app=app, stage="submit")
        assert not portal.writes
        ledger.store.stop(False)
        ledger.pause(app, True)
        assert operation.work(app=app, stage="submit")[0]["reason"] == "owner-paused"
        ledger.pause(app, False)
        ledger.approve(app, changed["digest"], submit=True)
        assert operation.work(app=app, stage="submit")[0]["state"] == State.SUBMISSION_VERIFIED
    assert delete_owner_data(ledger.store)["owner_private_data_deleted"]
    assert ledger.report(app)["evidence"] is None and ledger.report(app)["attempt"]


def test_official_provider_configuration_and_applicant_cli(ledger):
    for name, host, key in (("groq", "https://api.groq.com/openai/v1", "GROQ_API_KEY"),
                            ("gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY")):
        config = ProviderConfig(provider=name, base_url=host, api_key_env=key, model="test:model", allow_remote_labels=True)
        assert probe_provider(config)["state"] == "NETWORK_OPT_IN_REQUIRED"
        with pytest.raises(ValueError, match="official origin"):
            ProviderConfig(provider=name, base_url="https://wrong.example/v1", api_key_env=key, model="test", allow_remote_labels=True)
    cli = parser()
    record = approved("standard")
    ledger.register(record)
    result = dispatch(cli.parse_args(["applicant", "intake", record.entry_url, "--role", "software-engineering"]), ledger.store)
    assert result["applications"][0]["level"] == Level.L3
    assert dispatch(cli.parse_args(["applicant", "report", "--batch", result["batch"]]), ledger.store)[0]["state"] == State.APPLICATION_PREPARED
