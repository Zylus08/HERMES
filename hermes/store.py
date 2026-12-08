import json
import sqlite3
import sys
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from threading import Lock
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from .candidate import MAX_DOCUMENT, extract_document, read_bounded, staged_claims
from .ingestion import normalize
from .models import CandidateProfile, Job, Match, Mode, Prepared, REVIEW_ONLY, Resume, Role, ScreeningAnswer, StandingGrant, State, utcnow
from .security import MOCK_HOST, seal, sha256, unseal
from .task_diagnostics import trace_database


SCHEMA = """
CREATE TABLE profiles (synthetic INTEGER, revision INTEGER, data BLOB NOT NULL,
    PRIMARY KEY (synthetic, revision));
CREATE TABLE assets (id TEXT PRIMARY KEY, synthetic INTEGER NOT NULL, checksum TEXT NOT NULL, data BLOB NOT NULL);
CREATE TABLE staging (id TEXT PRIMARY KEY, created TEXT NOT NULL, data BLOB NOT NULL);
CREATE TABLE applications (
    id TEXT PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL, url TEXT NOT NULL, batch TEXT NOT NULL,
    mode TEXT NOT NULL, state TEXT NOT NULL, updated TEXT NOT NULL, reason TEXT, job TEXT, match TEXT,
    manifest TEXT, prepared BLOB, intervention BLOB, retries INTEGER NOT NULL DEFAULT 0, retry_at TEXT
);
CREATE INDEX queue ON applications (state, retry_at, updated);
CREATE TABLE events (
    seq INTEGER PRIMARY KEY, app TEXT NOT NULL REFERENCES applications(id),
    state TEXT NOT NULL, reason TEXT, timestamp TEXT NOT NULL
);
CREATE TABLE grants (
    id TEXT PRIMARY KEY, app TEXT REFERENCES applications(id), manifest TEXT, scope TEXT,
    expires TEXT NOT NULL, revoked INTEGER NOT NULL DEFAULT 0, remaining INTEGER NOT NULL
);
CREATE TABLE attempts (
    id TEXT PRIMARY KEY, app TEXT UNIQUE NOT NULL REFERENCES applications(id),
    grant_id TEXT NOT NULL REFERENCES grants(id), created TEXT NOT NULL, data BLOB NOT NULL,
    request_admitted INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE mock_receipts (
    attempt TEXT PRIMARY KEY REFERENCES attempts(id), reference TEXT UNIQUE NOT NULL,
    job_key TEXT NOT NULL, timestamp TEXT NOT NULL
);
CREATE TABLE settings (id TEXT PRIMARY KEY, value TEXT NOT NULL);
PRAGMA user_version = 1;
"""

PREPARATION = (
    State.VALIDATING_URL, State.PLATFORM_DETECTED, State.JOB_EXTRACTED, State.ELIGIBILITY_CHECKED,
    State.PROFILE_MATCHED, State.APPLICATION_PREPARED, State.FORM_DISCOVERED, State.FORM_IN_PROGRESS,
    State.READY_TO_SUBMIT,
)
TERMINAL = {State.CLOSED, State.INELIGIBLE, State.UNSUPPORTED, State.FAILED_TERMINAL,
            State.CANCELLED, State.SUBMISSION_VERIFIED}
SUBMISSION = {State.SUBMISSION_IN_PROGRESS, State.SUBMITTED_UNVERIFIED, State.SUBMISSION_AMBIGUOUS}
REVIEWABLE = {State.HUMAN_INPUT_REQUIRED, State.AUTHENTICATION_REQUIRED, State.BLOCKED,
              State.APPROVAL_REQUIRED, State.FORM_COMPLETED, State.FAILED_RETRYABLE}
NEXT = {
    State.QUEUED: {State.VALIDATING_URL},
    State.VALIDATING_URL: {State.PLATFORM_DETECTED, State.UNSUPPORTED},
    State.PLATFORM_DETECTED: {State.JOB_EXTRACTED, State.UNSUPPORTED},
    State.JOB_EXTRACTED: {State.ELIGIBILITY_CHECKED, State.CLOSED, State.AUTHENTICATION_REQUIRED, State.BLOCKED, State.UNSUPPORTED},
    State.ELIGIBILITY_CHECKED: {State.PROFILE_MATCHED, State.INELIGIBLE, State.HUMAN_INPUT_REQUIRED},
    State.PROFILE_MATCHED: {State.APPLICATION_PREPARED, State.HUMAN_INPUT_REQUIRED},
    State.APPLICATION_PREPARED: {State.FORM_DISCOVERED, State.AUTHENTICATION_REQUIRED, State.BLOCKED},
    State.FORM_DISCOVERED: {State.FORM_IN_PROGRESS},
    State.FORM_IN_PROGRESS: {State.HUMAN_INPUT_REQUIRED, State.FORM_COMPLETED, State.BLOCKED},
    State.FORM_COMPLETED: {State.APPROVAL_REQUIRED, State.READY_TO_SUBMIT},
    State.READY_TO_SUBMIT: {State.SUBMISSION_IN_PROGRESS, State.APPROVAL_REQUIRED},
    State.SUBMISSION_IN_PROGRESS: {State.SUBMITTED_UNVERIFIED, State.SUBMISSION_AMBIGUOUS},
    State.SUBMITTED_UNVERIFIED: {State.SUBMISSION_VERIFIED, State.SUBMISSION_AMBIGUOUS},
    State.SUBMISSION_AMBIGUOUS: {State.SUBMISSION_VERIFIED},
}


class Conflict(RuntimeError):
    pass


class ReadProjection:
    """Bounded process-local summaries keyed by the persisted sealed record."""

    def __init__(self, maximum: int = 8192):
        self.maximum = maximum
        self.entries = OrderedDict()
        self.lock = Lock()

    def get(self, identity, blobs, project):
        version = tuple(sha256(blob) if blob is not None else None for blob in blobs)
        with self.lock:
            cached = self.entries.get(identity)
            if cached and cached[0] == version:
                self.entries.move_to_end(identity)
                return cached[1]
        result = project(*blobs)
        with self.lock:
            self.entries[identity] = (version, result)
            self.entries.move_to_end(identity)
            if len(self.entries) > self.maximum:
                self.entries.popitem(last=False)
        return result


class Store:
    def __init__(self, path: Path):
        self.path = path.resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                for statement in SCHEMA.split(";"):
                    if statement.strip():
                        db.execute(statement)
            elif version != 1:
                raise Conflict("Unsupported database schema version")
            db.commit()

    @contextmanager
    def connect(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with trace_database(write):
            db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
            db.row_factory = sqlite3.Row
            try:
                db.execute("PRAGMA foreign_keys=ON")
                db.execute("PRAGMA synchronous=FULL")
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
                if write:
                    db.commit()
            finally:
                db.close()

    @contextmanager
    def worker(self, *, scope: str = "") -> Iterator[None]:
        suffix = self.path.suffix + (f".{scope}" if scope else "") + ".worker"
        with self.path.with_suffix(suffix).open("a+b") as file:
            file.seek(0)
            try:
                if sys.platform == "win32":
                    import msvcrt

                    msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise Conflict("Another worker owns this database") from exc
            yield

    @staticmethod
    def _row(db: sqlite3.Connection, app: str) -> sqlite3.Row:
        row = db.execute("SELECT * FROM applications WHERE id=?", (app,)).fetchone()
        if row is None:
            raise Conflict("Application does not exist")
        return row

    def get(self, app: str) -> dict[str, Any]:
        with self.connect() as db:
            row = dict(self._row(db, app))
            manifest_data = row.pop("prepared")
            row["has_intervention_details"] = bool(row.pop("intervention"))
            prepared = Prepared.model_validate_json(unseal(manifest_data)) if manifest_data else None
            row["resume"] = {"id": str(prepared.resume.id), "sha256": prepared.resume.sha256} if prepared else None
            row["events"] = [dict(event) for event in db.execute(
                "SELECT state, reason, timestamp FROM events WHERE app=? ORDER BY seq", (app,))]
            receipt = db.execute("""
                SELECT r.reference, r.job_key, r.timestamp, a.grant_id, a.created, a.id AS attempt
                FROM attempts a JOIN mock_receipts r ON r.attempt=a.id WHERE a.app=?
                """, (app,)).fetchone()
            row["evidence"] = dict(receipt) if receipt and row["state"] == State.SUBMISSION_VERIFIED else None
            for key in ("job", "match"):
                row[key] = json.loads(row[key]) if row[key] else None
            return row

    def queue(self, sources: list[str], mode: Mode, batch: UUID | None = None) -> list[dict[str, str]]:
        if not 1 <= len(sources) <= 1000:
            raise ValueError("Batch must have 1–1000 URLs")
        items = [normalize(source) for source in sources]
        batch_id = str(batch or uuid4())
        result = []
        with self.connect(write=True) as db:
            for url, fingerprint in items:
                found = db.execute("SELECT id, batch FROM applications WHERE fingerprint=?", (fingerprint,)).fetchone()
                if found:
                    result.append({"id": found["id"], "batch": found["batch"], "result": "duplicate"})
                    continue
                app = str(uuid4())
                now = utcnow().isoformat()
                db.execute("INSERT INTO applications(id,fingerprint,url,batch,mode,state,updated) VALUES (?,?,?,?,?,?,?)",
                           (app, fingerprint, url, batch_id, mode, State.QUEUED, now))
                db.execute("INSERT INTO events(app,state,timestamp) VALUES (?,?,?)", (app, State.QUEUED, now))
                result.append({"id": app, "batch": batch_id, "result": "queued"})
        return result

    def applications(self) -> list[dict[str, Any]]:
        with self.connect() as db:
            return [dict(row) for row in db.execute("SELECT id,url,batch,mode,state,reason,updated FROM applications ORDER BY rowid")]

    def runnable(self, app: str | None = None) -> list[str]:
        with self.connect() as db:
            rows = db.execute("""
                SELECT id FROM applications WHERE (state=? OR (state=? AND retry_at<=?))
                    AND (? IS NULL OR id=?) ORDER BY rowid
                """, (State.QUEUED, State.FAILED_RETRYABLE, utcnow().isoformat(), app, app))
            return [row[0] for row in rows]

    def _move(self, db: sqlite3.Connection, app: str, target: State, reason: str | None = None) -> None:
        current = State(self._row(db, app)["state"])
        allowed = set(NEXT.get(current, ()))
        if current in PREPARATION or current in REVIEWABLE:
            allowed.add(State.QUEUED)
        if current in PREPARATION:
            allowed.update({State.FAILED_RETRYABLE, State.FAILED_TERMINAL, State.BLOCKED})
        if current not in TERMINAL | SUBMISSION:
            allowed.add(State.CANCELLED)
        if target not in allowed:
            raise Conflict(f"Transition {current} → {target} denied")
        now = utcnow().isoformat()
        db.execute("UPDATE applications SET state=?,reason=?,updated=?,intervention=NULL WHERE id=?", (target, reason, now, app))
        db.execute("INSERT INTO events(app,state,reason,timestamp) VALUES (?,?,?,?)", (app, target, reason, now))

    def move(self, app: str, target: State, reason: str | None = None) -> None:
        with self.connect(write=True) as db:
            self._move(db, app, target, reason)

    def intervene(self, app: str, target: State, reason: str, question: str | None) -> None:
        with self.connect(write=True) as db:
            self._move(db, app, target, reason)
            if question:
                db.execute("UPDATE applications SET intervention=? WHERE id=?", (seal(question[:1000].encode()), app))

    def intervention(self, app: str) -> dict[str, str | None]:
        with self.connect() as db:
            row = self._row(db, app)
        return {"state": row["state"], "reason": row["reason"],
                "question": unseal(row["intervention"]).decode() if row["intervention"] else None}

    def resume(self, app: str) -> None:
        with self.connect(write=True) as db:
            if State(self._row(db, app)["state"]) not in REVIEWABLE:
                raise Conflict("Application is outside an operator review checkpoint")
            self._move(db, app, State.QUEUED, "operator-resume")

    def metadata(self, app: str, *, job: Job | None = None, match: Match | None = None,
                 manifest: str | None = None, prepared: Prepared | None = None) -> None:
        with self.connect(write=True) as db:
            if manifest is not None:
                db.execute("UPDATE grants SET revoked=1 WHERE app=? AND manifest<>?", (app, manifest))
            db.execute("""
                UPDATE applications SET job=COALESCE(?,job), match=COALESCE(?,match), manifest=COALESCE(?,manifest),
                    prepared=COALESCE(?,prepared) WHERE id=?
                """, (job.model_dump_json() if job else None, match.model_dump_json() if match else None,
                       manifest, seal(prepared.model_dump_json().encode()) if prepared else None, app))

    def review(self, app: str) -> Prepared:
        with self.connect() as db:
            row = self._row(db, app)
        if not row["prepared"]:
            raise Conflict("No prepared application is available")
        return Prepared.model_validate_json(unseal(row["prepared"]))

    def retry(self, app: str, reason: str) -> None:
        with self.connect(write=True) as db:
            count = self._row(db, app)["retries"] + 1
            next_time = (utcnow() + timedelta(seconds=5 * 2 ** min(count - 1, 3))).isoformat()
            db.execute("UPDATE applications SET retries=?,retry_at=? WHERE id=?", (count, next_time, app))
            self._move(db, app, State.FAILED_RETRYABLE if count <= 3 else State.FAILED_TERMINAL, reason)

    def stop(self, enabled: bool) -> None:
        with self.connect(write=True) as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES ('stop',?)", ("1" if enabled else "0",))

    @staticmethod
    def _stopped(db: sqlite3.Connection) -> bool:
        return db.execute("SELECT 1 FROM settings WHERE id='stop' AND value='1'").fetchone() is not None

    def stopped(self) -> bool:
        with self.connect() as db:
            return self._stopped(db)

    def set_private_setting(self, key: str, payload: object) -> None:
        with self.connect(write=True) as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, seal(json.dumps(payload).encode())))

    def private_setting(self, key: str) -> Any:
        with self.connect() as db:
            row = db.execute("SELECT value FROM settings WHERE id=?", (key,)).fetchone()
        return json.loads(unseal(row[0])) if row else None

    def private_settings(self, prefix: str) -> list[dict]:
        with self.connect() as db:
            rows = db.execute("SELECT value FROM settings WHERE instr(id,?)=1 ORDER BY id", (prefix,)).fetchall()
        return [json.loads(unseal(row[0])) for row in rows]

    def revoke_session(self, app: str) -> None:
        with self.connect(write=True) as db:
            self._row(db, app)
            db.execute("DELETE FROM settings WHERE id=?", (f"m4-session:{app}",))

    @staticmethod
    def _session_current(db: sqlite3.Connection, app: str, url: str) -> bool:
        row = db.execute("SELECT value FROM settings WHERE id=?", (f"m4-session:{app}",)).fetchone()
        if not row:
            return False
        session = json.loads(unseal(row[0]))
        return bool(session["url"] == url and datetime.fromisoformat(session["expires"]) > utcnow())

    def record_screening_answer(self, app: str, answer: ScreeningAnswer) -> int:
        row = self.get(app)
        job = row["job"]
        intervention = self.intervention(app)
        if (urlsplit(row["url"]).hostname != MOCK_HOST or not job or row["state"] != State.HUMAN_INPUT_REQUIRED
                or not intervention["question"] or answer.question != intervention["question"]
                or answer.category in REVIEW_ONLY or answer.sensitivity == "sensitive"):
            raise Conflict("Answer corrections require this application's unresolved question and reviewed, reusable facts")
        profile = self.profile(synthetic=True)
        if not set(answer.facts) <= {fact.id for fact in profile.facts if fact.current() and fact.sensitivity != "sensitive"}:
            raise Conflict("The answer requires current, non-sensitive verified fact references")
        approved = answer.model_copy(update={"scope": job["key"], "reuse": "exact", "equivalents": ()})
        existing = tuple(item for item in profile.answers if (item.question, item.scope) != (approved.question, approved.scope))
        return self.save_profile(profile.model_copy(update={"answers": (*existing, approved)})).revision

    def profile(self, synthetic: bool = False) -> CandidateProfile:
        with self.connect() as db:
            record = db.execute("SELECT data FROM profiles WHERE synthetic=? ORDER BY revision DESC LIMIT 1", (synthetic,)).fetchone()
        return CandidateProfile.model_validate_json(unseal(record[0])) if record else CandidateProfile(synthetic=synthetic)

    def save_profile(self, profile: CandidateProfile) -> CandidateProfile:
        updated = CandidateProfile.model_validate({**profile.model_dump(), "revision": profile.revision + 1})
        encrypted = seal(updated.model_dump_json().encode())
        with self.connect(write=True) as db:
            revision = db.execute("SELECT MAX(revision) FROM profiles WHERE synthetic=?", (profile.synthetic,)).fetchone()[0] or 0
            if revision != profile.revision:
                raise Conflict("Profile revision changed. Review against the current revision")
            for resume in updated.resumes:
                asset = db.execute("SELECT checksum FROM assets WHERE id=? AND synthetic=?", (str(resume.id), updated.synthetic)).fetchone()
                if not asset or asset[0] != resume.sha256:
                    raise Conflict("Résumé must reference a registered asset and its checksum")
            db.execute("INSERT INTO profiles VALUES (?,?,?)", (updated.synthetic, updated.revision, encrypted))
        return updated

    def stage(self, path: Path) -> str:
        return self.stage_bytes(path.name, read_bounded(path))

    def stage_bytes(self, filename: str, raw: bytes) -> str:
        if not 0 < len(raw) <= MAX_DOCUMENT:
            raise ValueError("Document must be between 1 byte and 8 MiB")
        name = Path(filename).name
        text = extract_document(Path(name), raw)
        stage = str(uuid4())
        payload = {"source": name, "sha256": sha256(raw), "text": text, "proposed_claims": staged_claims(text)}
        with self.connect(write=True) as db:
            db.execute("INSERT INTO staging VALUES (?,?,?)", (stage, utcnow().isoformat(), seal(json.dumps(payload).encode())))
        return stage

    def staged(self, stage: str) -> dict[str, Any]:
        with self.connect() as db:
            row = db.execute("SELECT data FROM staging WHERE id=?", (stage,)).fetchone()
        if row is None:
            raise Conflict("Staged document does not exist")
        return json.loads(unseal(row[0]))

    def register_resume(self, label: str, roles: tuple[Role, ...], data: bytes, *, synthetic: bool = False) -> Resume:
        if len(data) > MAX_DOCUMENT or not data.startswith(b"%PDF-"):
            raise ValueError("The browser slice accepts registered PDF résumés up to 8 MiB")
        extract_document(Path("resume.pdf"), data)
        resume = Resume(id=uuid4(), label=label, roles=roles, sha256=sha256(data))
        with self.connect(write=True) as db:
            db.execute("INSERT INTO assets VALUES (?,?,?,?)",
                       (str(resume.id), synthetic, resume.sha256, seal(data)))
        return resume

    def asset(self, resume: Resume) -> bytes:
        with self.connect() as db:
            record = db.execute("SELECT data FROM assets WHERE id=?", (str(resume.id),)).fetchone()
        if not record:
            raise Conflict("Résumé asset is missing")
        data = unseal(record[0])
        if sha256(data) != resume.sha256:
            raise Conflict("Résumé integrity check failed")
        return data

    def approve(self, app: str) -> str:
        grant = str(uuid4())
        with self.connect(write=True) as db:
            row = self._row(db, app)
            if row["state"] != State.APPROVAL_REQUIRED or row["mode"] != Mode.SUPERVISED or not row["manifest"]:
                raise Conflict("Application has no supervised approval checkpoint")
            approved = utcnow()
            db.execute("INSERT INTO grants(id,app,manifest,scope,expires,remaining) VALUES (?,?,?,?,?,1)",
                       (grant, app, row["manifest"], json.dumps({"approved_at": approved.isoformat(), "scope": "mock-application"}),
                        (approved + timedelta(minutes=30)).isoformat()))
            self._move(db, app, State.QUEUED, "approval-recorded")
        return grant

    def add_grant(self, policy: StandingGrant) -> str:
        grant = str(uuid4())
        if policy.domains != {MOCK_HOST} or policy.expires_at <= utcnow():
            raise Conflict("Standing grants require the synthetic host and a future expiry")
        with self.connect(write=True) as db:
            db.execute("INSERT INTO grants(id,scope,expires,remaining) VALUES (?,?,?,?)",
                       (grant, policy.model_dump_json(), policy.expires_at.isoformat(), policy.max_count))
        return grant

    def revoke(self, grant: str) -> None:
        with self.connect(write=True) as db:
            if not db.execute("UPDATE grants SET revoked=1 WHERE id=?", (grant,)).rowcount:
                raise Conflict("Authorization does not exist")

    def reserve(self, app: str, job: Job, match: Match, prepared: Prepared, manifest: str) -> str | None:
        now = utcnow()
        with self.connect(write=True) as db:
            row = self._row(db, app)
            host = urlsplit(row["url"]).hostname
            if (host != MOCK_HOST or self._stopped(db) or row["mode"] == Mode.COPILOT
                    or row["state"] != State.READY_TO_SUBMIT or row["manifest"] != manifest
                    or match.hard_failures or match.hard_unknown or job.key != prepared.job_key):
                return None
            binding = prepared.submission_scope
            if binding is not None and (binding.employer != job.employer or binding.job_key != job.key or binding.job_url != row["url"]
                                        or binding.destination != row["url"] + "/submit" or binding.declarations):
                return None
            if binding and binding.session_required and not self._session_current(db, app, row["url"]):
                return None
            current_revision = db.execute("SELECT MAX(revision) FROM profiles WHERE synthetic=1").fetchone()[0]
            if current_revision != prepared.profile_revision:
                return None
            for grant in db.execute("SELECT * FROM grants WHERE revoked=0 AND remaining>0 ORDER BY rowid"):
                if datetime.fromisoformat(grant["expires"]) <= now:
                    continue
                if row["mode"] == Mode.SUPERVISED:
                    allowed = grant["app"] == app and grant["manifest"] == manifest
                elif grant["app"] or not grant["scope"]:
                    allowed = False
                else:
                    scope = StandingGrant.model_validate_json(grant["scope"])
                    allowed = (str(scope.batch) == row["batch"] and host in scope.domains and job.category in scope.roles
                               and match.score >= scope.minimum_score and prepared.resume.id in scope.resumes
                               and {answer.category for answer in prepared.answers} <= scope.categories)
                if allowed:
                    attempt = str(uuid4())
                    db.execute("UPDATE grants SET remaining=remaining-1 WHERE id=?", (grant["id"],))
                    db.execute("INSERT INTO attempts(id,app,grant_id,created,data) VALUES (?,?,?,?,?)",
                               (attempt, app, grant["id"], now.isoformat(), seal(prepared.model_dump_json().encode())))
                    self._move(db, app, State.SUBMISSION_IN_PROGRESS, "authorization-reserved")
                    return attempt
        return None

    def admit(self, attempt: str) -> Prepared | None:
        with self.connect(write=True) as db:
            if self._stopped(db):
                return None
            row = db.execute("""
                SELECT a.data, a.app, p.url FROM attempts a JOIN grants g ON g.id=a.grant_id
                JOIN applications p ON p.id=a.app
                WHERE a.id=? AND a.request_admitted=0 AND g.revoked=0 AND julianday(g.expires)>julianday(?)
                AND p.state=?
                """, (attempt, utcnow().isoformat(), State.SUBMISSION_IN_PROGRESS)).fetchone()
            if not row or urlsplit(row["url"]).hostname != MOCK_HOST:
                return None
            prepared = Prepared.model_validate_json(unseal(row["data"]))
            if db.execute("SELECT MAX(revision) FROM profiles WHERE synthetic=1").fetchone()[0] != prepared.profile_revision:
                return None
            scope = prepared.submission_scope
            if scope and scope.session_required and not self._session_current(db, row["app"], row["url"]):
                return None
            db.execute("UPDATE attempts SET request_admitted=1 WHERE id=?", (attempt,))
            return prepared

    def record_receipt(self, attempt: str, job_key: str) -> str:
        reference = f"HERMES-{uuid4().hex.upper()}"
        with self.connect(write=True) as db:
            db.execute("INSERT INTO mock_receipts VALUES (?,?,?,?)", (attempt, reference, job_key, utcnow().isoformat()))
        return reference

    def verify(self, app: str, reference: str | None = None) -> bool:
        with self.connect(write=True) as db:
            row = self._row(db, app)
            state = State(row["state"])
            if state not in SUBMISSION:
                return state == State.SUBMISSION_VERIFIED
            receipt = db.execute("""
                SELECT r.* FROM mock_receipts r JOIN attempts a ON a.id=r.attempt
                WHERE a.app=? AND a.request_admitted=1
                """, (app,)).fetchone()
            if receipt and receipt["job_key"] == json.loads(row["job"])["key"] and (reference is None or receipt["reference"] == reference):
                if state == State.SUBMISSION_IN_PROGRESS:
                    self._move(db, app, State.SUBMITTED_UNVERIFIED, "receipt-recovered")
                self._move(db, app, State.SUBMISSION_VERIFIED, "matching-synthetic-receipt")
                return True
            if state != State.SUBMISSION_AMBIGUOUS:
                self._move(db, app, State.SUBMISSION_AMBIGUOUS, "confirmation-unavailable")
            return False

    def recover(self) -> None:
        for row in self.applications():
            app, state = row["id"], State(row["state"])
            try:
                if state in PREPARATION or (state == State.FORM_COMPLETED and row["mode"] != Mode.COPILOT):
                    self.move(app, State.QUEUED, "pre-submission-recovery")
                elif state in {State.SUBMISSION_IN_PROGRESS, State.SUBMITTED_UNVERIFIED}:
                    self.verify(app)
            except Conflict:
                if self.get(app)["state"] != State.CANCELLED:
                    raise
