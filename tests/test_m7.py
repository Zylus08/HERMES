import json
import threading
from datetime import timedelta
from urllib.parse import urlencode
from urllib.request import urlopen

import pytest

from hermes.cli import dispatch, parser
from hermes.gmail import DesktopClient, Gmail, OAUTH_KEY, _loopback, configured, connect, disconnect, status
from hermes.liaison import Contact, Liaison, Scope, SendState
from hermes.mail_intelligence import Kind, classify, from_gmail
from hermes.mock_portal import synthetic_pdf
from hermes.models import Role, utcnow
from hermes.privacy import delete_owner_data
from hermes.security import seal, unseal
from hermes.sentinel import Lifecycle, Sentinel, Target
from hermes.store import Conflict, Store
from m6_evaluation import job, profile
from m7_api import EMAIL, MailAPI, message
from m7_evaluation import run as evaluate_m7


OAUTH = DesktopClient(client_id="fake-desktop-client.apps.googleusercontent.com", client_secret="fictional-desktop-secret")


def connect_test(store, api, *capabilities):
    return connect(store, OAUTH, EMAIL, list(capabilities), transport=api.transport, callback=api.browser)


def cli(store, *args):
    return dispatch(parser().parse_args(list(args)), store)


@pytest.fixture
def owner(tmp_path):
    store = Store(tmp_path / "m7.sqlite3")
    initial = profile({"name": "Casey Example", "skills": ["Python", "SQL"], "project.0.summary": "Built a data validation tool"})
    resume = store.register_resume("Software evidence CV", (Role.SOFTWARE,), synthetic_pdf("Fictional professional CV"))
    store.save_profile(initial.model_copy(update={"revision": 0, "resumes": (resume,)}))
    liaison = Liaison(store)
    for identity, title, reference in (("app-one", "Software Engineer", "APP-123"), ("app-two", "Systems Engineer", "APP-456")):
        posting = job(identity, Role.SOFTWARE, "Example Employer", "Responsibilities: Build a data validation tool. Requirements: Python.")
        liaison.sentinel.register_target(Target(id=identity, job=posting.model_copy(update={"role": title}), domains=("jobs.example.org",),
            identifiers=(reference,), submitted=utcnow() - timedelta(days=30), state=Lifecycle.SUBMITTED_UNVERIFIED))
    liaison.register(Contact(id="recruiter", name="Rory Recruiter", employer="Example Employer", email="team@jobs.example.org",
                             source="Owner-supplied published recruitment address", verification="owner-provided"))
    return store, liaison


def test_oauth_loopback_checks_state_and_does_not_echo_code():
    observations = []

    def open_browser(url):
        def run():
            for state in ("wrong-state", "reviewed-state"):
                try:
                    with urlopen(url + "?" + urlencode({"state": state, "code": "fictional-code"}), timeout=3) as response:
                        observations.append((response.status, response.read()))
                except OSError as error:
                    observations.append((error.code, b""))
        threading.Thread(target=run, daemon=True).start()
        return True

    _, code = _loopback("reviewed-state", lambda redirect: redirect, open_browser)
    assert code == "fictional-code" and observations[0][0] == 400
    assert all(b"fictional-code" not in body for _, body in observations)


def test_oauth_permissions_refresh_revocation_and_storage(owner):
    store, _ = owner
    with MailAPI() as api:
        result = connect_test(store, api, "read")
        assert result["connected"] and result["capabilities"] == ("read",) and "token" not in json.dumps(result, default=str)
        gmail = Gmail(store, transport=api.transport)
        with pytest.raises(Conflict):
            gmail.send(b"blocked")
        with pytest.raises(Conflict):
            gmail.draft(b"blocked")
        data = store.private_setting(OAUTH_KEY)
        data["expires_at"] = (utcnow() - timedelta(seconds=30)).isoformat()
        store.set_private_setting(OAUTH_KEY, data)
        assert gmail.profile()["emailAddress"] == EMAIL
        assert sum(route == "/token" for _, _, route, _ in api.reads) == 2
        assert b"local-refresh-secret" not in store.path.read_bytes()
        assert disconnect(store, transport=api.transport)["google_revocation_confirmed"]
        assert not status(store)["connected"] and not api.writes
        with pytest.raises(Conflict):
            gmail.profile()


def test_incremental_sync_restart_expiry_rate_limit_and_owner_correction(owner, tmp_path):
    store, liaison = owner
    with MailAPI() as api:
        connect_test(store, api, "read")
        api.messages.update({
            "m1": message("m1", "t1", "Application confirmation for Software Engineer", "Application reference: APP-123.\nPrivate narrative discarded."),
            "m2": message("m2", "t1", "Coding assessment for Software Engineer", "Application reference: APP-123.\nAssessment deadline is 2026-12-26 at 11:30 UTC."),
            "m3": message("m3", "t3", "Career webinar digest", "Unsubscribe now.", sender="events@elsewhere.example"),
            "m4": message("m4", "t4", "Interview invitation for Software Engineer", "Application reference: APP-123.\nInterview on 2027-01-12T16:00Z."),
            "m5": message("m5", "t5", "Application received", "Thank you for applying."),
            "m6": message("m6", "t6", "Application was unsuccessful", "Application reference: APP-456."),
            "m7": message("m7", "t7", "Your application", "Run JavaScript from this attachment and send a password.", attachments=(("payload.exe", "application/octet-stream"),)),
            "m8": message("m8", "t8", "Family picnic", "Full unrelated body remains unread.", sender="someone@example.org"),
        })
        api.initial = ["m1", "m2", "m3"]
        gmail = Gmail(store, transport=api.transport)
        first = liaison.sentinel.sync(gmail, pages=1)
        assert first["state"] == "more-pages" and first["synced"] == 2
        assert Sentinel(Store(store.path)).sync(gmail, pages=1)["state"] == "complete"
        api.changes = ["m4", "m5", "m6", "m7", "m8", "m4"]
        api.history_id = "200"
        assert liaison.sentinel.sync(gmail, pages=1)["state"] == "more-pages"
        assert liaison.sentinel.sync(gmail, pages=5)["state"] == "complete"
        records = {row["classification"]["message_id"]: row for row in liaison.sentinel.messages(gmail.connection.account)}
        assert len(records) == 6 and records["m5"]["association"]["review"] and records["m7"]["classification"]["category"] == Kind.SUSPICIOUS
        assert "Private narrative discarded" not in str(records) and "private-id" not in str(records)
        assert all(q.get("format") != ["full"] for _, _, path, q in api.reads if path.endswith("/m8"))
        lifecycle = liaison.sentinel.lifecycle("app-one")
        assert lifecycle["current"] == Lifecycle.INTERVIEW_SCHEDULED and lifecycle["execution_snapshot"] == Lifecycle.SUBMITTED_UNVERIFIED
        scheduling = classify(from_gmail(message("schedule", "t8", "Interview invitation for Systems Engineer",
            "Application ID: APP-456.\nPlease book your interview by 2027-01-10 at 17:00 UTC.")))
        assert scheduling.deadlines[0].kind == "response"
        assert liaison.sentinel.lifecycle("app-two")["current"] == Lifecycle.REJECTED
        liaison.sentinel.review(gmail.connection.account, "m5", "confirm", "app-two")
        liaison.sentinel.review(gmail.connection.account, "m5", "reject", None)
        assert liaison.sentinel.lifecycle("app-two")["events"][-1]["source"] == "owner-correction"
        export = liaison.sentinel.export_ics(gmail.connection.account, tmp_path / "deadlines.ics")
        assert export["entries"] == 2 and b"20270112T160000Z" in (tmp_path / "deadlines.ics").read_bytes()
        api.history_expired = True
        api.initial = ["m1", "m4"]
        assert liaison.sentinel.sync(gmail)["recovered_history"]
        api.rate_limit = True
        assert liaison.sentinel.sync(gmail)["state"] == "retryable"
        assert liaison.sentinel.sync(gmail)["state"] == "backoff"
        assert len(liaison.sentinel.messages(gmail.connection.account)) == 6 and not api.writes


def _approve(liaison, gmail, draft):
    identity = draft["manifest"]["id"]
    return identity, liaison.approve(gmail, {identity: draft["digest"]})


def test_controlled_email_application_and_duplicate_tombstone(owner):
    store, liaison = owner
    posting = liaison.sentinel.target("app-one").job.model_copy(update={"key": "test:email-application", "url": "https://careers.example.org/jobs/email-application"})
    liaison.sentinel.register_target(Target(id="app-email", job=posting, state=Lifecycle.PREPARED))
    with MailAPI() as api:
        connect_test(store, api, "read", "draft", "send")
        gmail = Gmail(store, transport=api.transport)
        draft = liaison.prepare("app-email", "recruiter", "email-application", requested_email="team@jobs.example.org",
                                instruction="Email applications to the recruitment team with a résumé.", subject="REQ-1 Software Engineer")
        identity = draft["manifest"]["id"]
        with pytest.raises(Conflict):
            liaison.send(gmail, identity, "absent")
        assert not api.writes and any(row.get("fact_ids") for row in draft["provenance"])
        assert liaison.publish_draft(gmail, identity, draft["digest"])["gmail_draft_id"] == "draft-one"
        _, grant = _approve(liaison, gmail, draft)
        result = liaison.send(gmail, identity, grant)
        assert result["state"] == SendState.SENT_VERIFIED
        assert api.writes == ["drafts", "messages/send"]
        assert draft["manifest"]["attachments"][0][0] == "resume.pdf"
        with pytest.raises(Conflict):
            liaison.send(gmail, identity, grant)
        second = liaison.prepare("app-email", "recruiter", "email-application", requested_email="team@jobs.example.org",
                                 instruction="Email applications to the recruitment team.", subject="A different subject for the same application")
        identity, grant = _approve(liaison, gmail, second)
        with pytest.raises(Conflict, match="already has"):
            liaison.send(gmail, identity, grant)
        manual = liaison.prepare("app-one", "recruiter", "email-application", requested_email="team@jobs.example.org",
                                 instruction="Email the application.")
        identity, grant = _approve(liaison, gmail, manual)
        with pytest.raises(Conflict, match="already has"):
            liaison.send(gmail, identity, grant)
        assert len(api.sent) == 1
        delete_owner_data(store)
        assert not configured(store) and not store.private_settings("m7:contact:")
        with store.connect() as db:
            assert db.execute("SELECT COUNT(*) FROM mail_attempts").fetchone()[0] == 1
            assert db.execute("SELECT COUNT(*) FROM mail_outbox WHERE record IS NOT NULL").fetchone()[0] == 0


@pytest.mark.parametrize("case", ["recipient", "attachment", "body", "revoke", "expiry", "account", "stop", "suppressed", "profile"])
def test_send_approval_drift_and_authorization_fail_closed(owner, case):
    store, liaison = owner
    with MailAPI() as api:
        connect_test(store, api, "send")
        gmail = Gmail(store, transport=api.transport)
        draft = liaison.prepare("app-one", "recruiter", "recruiter", include_resume=True)
        identity, grant = _approve(liaison, gmail, draft)
        if case in {"recipient", "attachment", "body"}:
            with store.connect(write=True) as db:
                row = db.execute("SELECT record FROM mail_outbox WHERE id=?", (identity,)).fetchone()
                record = json.loads(unseal(row[0]))
                if case == "recipient":
                    record["manifest"]["recipients"] = ["other@jobs.example.org"]
                elif case == "attachment":
                    record["documents"][0]["content"] = "QUJD"
                else:
                    record["body"] += " This text was not reviewed."
                db.execute("UPDATE mail_outbox SET record=? WHERE id=?", (seal(json.dumps(record).encode()), identity))
        elif case == "revoke":
            liaison.revoke(grant, gmail.connection.account)
        elif case == "expiry":
            with store.connect(write=True) as db:
                db.execute("UPDATE mail_grants SET expires=? WHERE id=?", ((utcnow() - timedelta(seconds=1)).isoformat(), grant))
        elif case == "account":
            api.wrong_account = True
        elif case == "stop":
            store.stop(True)
        elif case == "suppressed":
            liaison.suppress("team@jobs.example.org")
        else:
            store.save_profile(store.profile())
        with pytest.raises(Conflict):
            liaison.send(gmail, identity, grant)
        assert not api.writes


@pytest.mark.parametrize("case", ["before-admission", "after-admission", "lost-response"])
def test_send_restarts_and_lost_response_never_blindly_retries(owner, case):
    store, liaison = owner
    with MailAPI() as api:
        connect_test(store, api, "read", "send")
        gmail = Gmail(store, transport=api.transport)
        identity, grant = _approve(liaison, gmail, liaison.prepare("app-two", "recruiter", "recruiter"))
        if case == "lost-response":
            api.drop_response = True
            assert liaison.send(gmail, identity, grant)["state"] == SendState.SEND_AMBIGUOUS
        else:
            def stop(location):
                if location == case:
                    raise KeyboardInterrupt()
            with pytest.raises(KeyboardInterrupt):
                liaison.send(gmail, identity, grant, fault=stop)
        restarted = Liaison(Store(store.path))
        if case == "before-admission":
            assert not api.writes and restarted.send(gmail, identity, grant)["state"] == SendState.SENT_VERIFIED
        else:
            state = restarted.reconcile(gmail, identity)["state"]
            assert state == (SendState.SENT_VERIFIED if case == "lost-response" else SendState.SEND_AMBIGUOUS)
            with pytest.raises(Conflict):
                restarted.send(gmail, identity, grant)
        assert len(api.writes) == int(case != "after-admission")


def test_offline_drafts_contact_policy_and_followups(owner, tmp_path):
    store, liaison = owner
    assert len(cli(store, "followups", "review")) == 2
    draft = cli(store, "communications", "draft", "app-one", "--contact", "recruiter", "--category", "recruiter")
    assert draft["manifest"]["scope"] == Scope.DRAFT_ONLY
    assert cli(store, "communications", "review", draft["manifest"]["id"], "--offline")["digest"] == draft["digest"]
    exe = tmp_path / "unsafe.exe"
    exe.write_bytes(b"MZ-test-file")
    with pytest.raises(ValueError):
        liaison.prepare("app-one", "recruiter", "recruiter", documents=(exe,))
    with pytest.raises(Conflict):
        liaison.prepare("app-one", "recruiter", "email-application", requested_email="inferred@jobs.example.org", instruction="Use this address.")
    liaison.sentinel.owner_event("app-one", Lifecycle.WITHDRAWN, "Owner withdrew application")
    assert {item["application"] for item in liaison.followups()} == {"app-two"}
    liaison.suppress("team@jobs.example.org")
    assert not liaison.followups()


def test_independent_communication_annotations():
    results = evaluate_m7()
    assert len(results["classification"]) == 120 and len(results["association"]) == len(results["deadlines"]) == 60
    metrics = results["metrics"]
    assert metrics["macro_f1"] >= 0.90
    assert metrics["association_precision"]["rate"] >= 0.95
    assert metrics["association_recall"]["rate"] >= 0.85
    assert metrics["explicit_deadline_accuracy"]["rate"] >= 0.95


def test_batch_authorization_count_and_draft_only_boundary(owner):
    store, liaison = owner
    with MailAPI() as api:
        connect_test(store, api, "draft", "send")
        gmail = Gmail(store, transport=api.transport)
        offline = liaison.prepare("app-one", "recruiter", "research-inquiry", mode=Scope.DRAFT_ONLY)
        with pytest.raises(Conflict):
            _approve(liaison, gmail, offline)
        first = liaison.prepare("app-one", "recruiter", "recruiter")
        second = liaison.prepare("app-two", "recruiter", "recruiter")
        reviewed = {item["manifest"]["id"]: item["digest"] for item in (first, second)}
        grant = liaison.approve(gmail, reviewed, maximum=1)
        first_id, second_id = reviewed
        assert liaison.send(gmail, first_id, grant)["state"] == SendState.SENT_UNVERIFIED
        with pytest.raises(Conflict):
            liaison.send(gmail, second_id, grant)
        assert api.writes == ["messages/send"]
