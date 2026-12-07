from datetime import timedelta
from uuid import UUID

import pytest

from hermes.engine import Engine
from hermes.mock_portal import ORIGIN, seed_profile
from hermes.models import Category, Mode, Role, StandingGrant, State, utcnow
from hermes.security import MOCK_HOST
from hermes.store import Conflict, Store


@pytest.fixture
def store(tmp_path):
    database = Store(tmp_path / "browser.sqlite3")
    seed_profile(database)
    return database


def queue_one(store, scenario, *, platform="greenhouse", mode=Mode.SUPERVISED):
    return store.queue([f"{ORIGIN}/{platform}/{scenario}"], mode)[0]


def count(store, table, app):
    with store.connect() as db:
        if table == "receipt":
            return db.execute("SELECT COUNT(*) FROM mock_receipts r JOIN attempts a ON a.id=r.attempt WHERE a.app=?", (app,)).fetchone()[0]
        return db.execute("SELECT COUNT(*) FROM attempts WHERE app=?", (app,)).fetchone()[0]


@pytest.mark.parametrize("platform,scenario", [("greenhouse", "standard"), ("lever", "multi-step"), ("ashby", "dynamic")])
def test_full_application_with_review_persistence_and_evidence(store, platform, scenario):
    app = queue_one(store, scenario, platform=platform)["id"]
    [queued] = Engine(store).run(app)
    assert queued["state"] == State.APPROVAL_REQUIRED and count(store, "attempt", app) == 0
    prepared = store.review(app)
    assert prepared.resume.roles == (Role.SOFTWARE,) and prepared.profile_revision == 1
    facts = {answer.name: answer for answer in prepared.answers}
    assert facts["relocation"].value == "Yes" and facts["relocation"].answer_id
    assert all(answer.facts for answer in prepared.answers)
    if scenario == "dynamic":
        assert facts["start"].value == "2027-01-11"
    approval = store.approve(app)
    [result] = Engine(Store(store.path)).run(app)
    assert result["state"] == State.SUBMISSION_VERIFIED
    assert result["match"]["score"] == 100
    assert result["evidence"]["grant_id"] == approval
    assert result["evidence"]["reference"].startswith("HERMES-")
    duplicate = queue_one(store, scenario, platform=platform)
    assert duplicate["id"] == app and duplicate["result"] == "duplicate"
    assert Engine(store).run() == [] and count(store, "receipt", app) == 1
    assert "avery@example.invalid" not in str(result)


def test_browser_gates_and_batch_continues(store, monkeypatch):
    cases = {
        "unknown": State.HUMAN_INPUT_REQUIRED, "different-location": State.HUMAN_INPUT_REQUIRED,
        "legal": State.HUMAN_INPUT_REQUIRED, "invalid": State.HUMAN_INPUT_REQUIRED,
        "closed": State.CLOSED, "expired": State.CLOSED, "login": State.AUTHENTICATION_REQUIRED,
        "mfa": State.AUTHENTICATION_REQUIRED, "captcha": State.BLOCKED, "unsafe-redirect": State.BLOCKED,
        "injection": State.BLOCKED, "ineligible": State.INELIGIBLE, "redirect": State.FORM_COMPLETED,
        "retry": State.FAILED_RETRYABLE, "unsupported-fixture": State.UNSUPPORTED,
    }
    queued = store.queue([f"{ORIGIN}/lever/{case}" for case in cases], Mode.COPILOT)
    results = Engine(store).run()
    assert [entry["id"] for entry in results] == [item["id"] for item in queued]
    for result in results:
        name = result["url"].rsplit("/", 1)[1]
        assert result["state"] == cases[name], result
        assert count(store, "attempt", result["id"]) == 0
        if name in {"unknown", "legal", "different-location"}:
            question = store.intervention(result["id"])["question"]
            assert question and question not in str(result)
    # Check the queue before its scheduled retry, independent of fixture runtime.
    from datetime import datetime, timedelta

    retry_at = next(result["retry_at"] for result in results if result["retry_at"])
    monkeypatch.setattr("hermes.store.utcnow", lambda: datetime.fromisoformat(retry_at) - timedelta(seconds=1))
    assert Engine(store).run() == []


def test_http_ok_is_not_a_confirmation_and_never_retries(store):
    app = queue_one(store, "ambiguous")["id"]
    Engine(store).run(app)
    store.approve(app)
    [result] = Engine(store).run(app)
    assert result["state"] == State.SUBMISSION_AMBIGUOUS and result["evidence"] is None
    assert count(store, "attempt", app) == 1 and count(store, "receipt", app) == 0
    with pytest.raises(Conflict):
        store.resume(app)
    assert Engine(Store(store.path)).run(app) == []
    assert not store.verify(app)


@pytest.mark.parametrize("checkpoint,expected,receipts", [
    ("before-reservation", State.SUBMISSION_VERIFIED, 1),
    ("after-reservation", State.SUBMISSION_AMBIGUOUS, 0),
    ("after-browser-submit", State.SUBMISSION_VERIFIED, 1),
    ("after-confirmation", State.SUBMISSION_VERIFIED, 1),
])
def test_restart_reconciles_crash_without_a_second_submission(store, checkpoint, expected, receipts):
    app = queue_one(store, "standard")["id"]
    Engine(store).run(app)
    store.approve(app)

    def crash(location):
        if location == checkpoint:
            raise RuntimeError("injected process interruption")

    with pytest.raises(RuntimeError, match="injected"):
        Engine(store, fault=crash).run(app)
    recovered = Store(store.path)
    Engine(recovered).run(app)
    assert recovered.get(app)["state"] == expected
    assert count(recovered, "attempt", app) == 1 and count(recovered, "receipt", app) == receipts
    assert Engine(recovered).run(app) == []


def test_changed_profile_invalidates_approval_and_emergency_stop_blocks_execution(store):
    app = queue_one(store, "standard")["id"]
    Engine(store).run(app)
    store.approve(app)
    store.save_profile(store.profile(synthetic=True))
    store.stop(True)
    assert Engine(store).run() == [] and store.get(app)["state"] == State.QUEUED
    store.stop(False)
    [row] = Engine(store).run(app)
    assert row["state"] == State.APPROVAL_REQUIRED and count(store, "attempt", app) == 0


def test_standing_grants_enforce_scope_limit_and_revocation(store):
    batch = store.queue([f"{ORIGIN}/greenhouse/standard", f"{ORIGIN}/lever/multi-step", f"{ORIGIN}/ashby/dynamic"], Mode.AUTONOMOUS)
    resume = store.profile(synthetic=True).resumes[0]
    policy = StandingGrant(batch=UUID(batch[0]["batch"]), domains={MOCK_HOST}, roles={Role.SOFTWARE},
                           minimum_score=85, resumes={resume.id}, categories={Category.FACTUAL, Category.RELOCATION},
                           max_count=1, expires_at=utcnow() + timedelta(minutes=10), allow_submit=True)
    revoked = store.add_grant(policy)
    store.revoke(revoked)
    assert {item["state"] for item in Engine(store).run()} == {State.APPROVAL_REQUIRED}
    with pytest.raises(Conflict, match="synthetic"):
        store.add_grant(policy.model_copy(update={"domains": {"jobs.lever.co"}}))
    grant = store.add_grant(policy)
    for item in batch:
        store.resume(item["id"])
    first, second, third = Engine(store).run()
    assert first["state"] == State.SUBMISSION_VERIFIED and first["evidence"]["grant_id"] == grant
    assert second["state"] == third["state"] == State.APPROVAL_REQUIRED
    assert count(store, "attempt", second["id"]) == count(store, "attempt", third["id"]) == 0


def test_revocation_after_reservation_prevents_request_admission(store):
    app = queue_one(store, "standard")["id"]
    Engine(store).run(app)
    grant = store.approve(app)

    def revoke(checkpoint):
        if checkpoint == "after-reservation":
            store.revoke(grant)

    [row] = Engine(store, fault=revoke).run(app)
    assert row["state"] == State.SUBMISSION_AMBIGUOUS
    with store.connect() as db:
        assert db.execute("SELECT request_admitted FROM attempts WHERE app=?", (app,)).fetchone()[0] == 0
    assert count(store, "receipt", app) == 0


def test_verified_screening_answer_can_resume_a_paused_fixture(store):
    from hermes.models import ScreeningAnswer

    app = queue_one(store, "different-location")["id"]
    Engine(store).run(app)
    prompt = store.intervention(app)["question"]
    assert prompt and "Mumbai" in prompt
    profile = store.profile(synthetic=True)
    fact = profile.general_facts()["location.preference"]
    answer = ScreeningAnswer(question=prompt, answer="No", facts=(fact.id,), category=Category.RELOCATION,
                             context="Mumbai; six-month internship", verified_at=utcnow())
    store.save_profile(profile.model_copy(update={"answers": (*profile.answers, answer)}))
    store.resume(app)
    [result] = Engine(store).run(app)
    assert result["state"] == State.APPROVAL_REQUIRED
    assert next(entry.value for entry in store.review(app).answers if entry.name == "relocation") == "No"
