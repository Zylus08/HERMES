"""Separate live capabilities, owner consent, and crash-safe attempt ledger."""

import json
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from pydantic import Field

from .live_contract import Capability, LiveBlocked, OwnerPolicy, Scope, WRITES
from .models import AnswerUsed, Job, Match, Model, State, utcnow
from .resolver import sanitize
from .security import seal, sha256, unseal
from .store import Conflict, Store


SCHEMA = (
    """CREATE TABLE IF NOT EXISTS live_capabilities (
        id TEXT PRIMARY KEY, job_key TEXT UNIQUE NOT NULL, digest TEXT NOT NULL, policy BLOB NOT NULL, revoked INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS live_applications (
        id TEXT PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL, capability TEXT NOT NULL REFERENCES live_capabilities(id),
        batch TEXT NOT NULL, url TEXT NOT NULL, scope TEXT NOT NULL, state TEXT NOT NULL, updated TEXT NOT NULL,
        reason TEXT, manifest TEXT, prepared BLOB)""",
    """CREATE TABLE IF NOT EXISTS live_owner_grants (
        id TEXT PRIMARY KEY, app TEXT REFERENCES live_applications(id), batch TEXT NOT NULL, scopes BLOB NOT NULL,
        approved TEXT NOT NULL, expires TEXT NOT NULL, remaining INTEGER NOT NULL, revoked INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS live_attempts (
        id TEXT PRIMARY KEY, app TEXT UNIQUE NOT NULL REFERENCES live_applications(id), grant_id TEXT NOT NULL REFERENCES live_owner_grants(id),
        admitted TEXT NOT NULL, destination TEXT NOT NULL, evidence BLOB, evidence_expires TEXT)""",
    """CREATE TABLE IF NOT EXISTS live_events (
        seq INTEGER PRIMARY KEY, app TEXT NOT NULL REFERENCES live_applications(id), state TEXT NOT NULL, reason TEXT NOT NULL, occurred TEXT NOT NULL)""",
)


class Manifest(Model):
    capability_id: str
    capability_digest: str
    job: Job
    match: Match
    form_url: str
    destination: str
    form_digest: str
    form_review_text: str
    profile_revision: int
    resume_id: UUID
    resume_sha256: str
    upload_field: str
    answers: tuple[AnswerUsed, ...]
    static_fields: tuple[tuple[str, str], ...]

    def digest(self) -> str:
        return sha256(self.model_dump_json().encode())


class Evidence(Model):
    job_key: str
    destination: str
    http_status: int = Field(ge=100, le=599)
    response_sha256: str
    reference: str | None = None


FINAL = {State.SUBMISSION_VERIFIED, State.SUBMITTED_UNVERIFIED, State.SUBMISSION_AMBIGUOUS,
         State.SUBMISSION_IN_PROGRESS, State.CANCELLED, State.FAILED_TERMINAL}


class LiveLedger:
    def __init__(self, store: Store):
        self.store = store
        with store.connect(write=True) as db:
            for statement in SCHEMA:
                db.execute(statement)

    @staticmethod
    def _set(db, app: str, state: State, reason: str) -> None:
        now = utcnow().isoformat()
        db.execute("UPDATE live_applications SET state=?,reason=?,updated=? WHERE id=?", (state, reason, now, app))
        db.execute("INSERT INTO live_events(app,state,reason,occurred) VALUES (?,?,?,?)", (app, state, reason, now))

    @staticmethod
    def _cap(db, identity: str) -> Capability:
        row = db.execute("SELECT policy,revoked FROM live_capabilities WHERE id=?", (identity,)).fetchone()
        if row is None or row["revoked"]:
            raise LiveBlocked("No active tenant capability is registered for this application")
        return Capability.model_validate_json(unseal(row["policy"]))

    def register(self, capability: Capability) -> None:
        if capability.expires_at <= utcnow():
            raise LiveBlocked("Register a current, reviewed tenant permission record")
        with self.store.connect(write=True) as db:
            previous = db.execute("SELECT job_key,digest FROM live_capabilities WHERE id=?", (capability.id,)).fetchone()
            if previous and previous["job_key"] != capability.job_key:
                raise Conflict("A capability identifier cannot be reassigned to a different canonical job")
            if db.execute("SELECT 1 FROM live_capabilities WHERE job_key=? AND id<>?", (capability.job_key, capability.id)).fetchone():
                raise Conflict("This canonical tenant job already has a capability record")
            db.execute("""
                INSERT INTO live_capabilities(id,job_key,digest,policy) VALUES(?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET digest=excluded.digest,policy=excluded.policy,revoked=0
                """, (capability.id, capability.job_key, capability.digest(), seal(capability.model_dump_json().encode())))
            if previous and previous["digest"] != capability.digest():
                self._revoke_for_cap(db, capability.id)

    def capabilities(self) -> list[dict]:
        with self.store.connect() as db:
            rows = db.execute("SELECT id,job_key,policy,revoked FROM live_capabilities ORDER BY id").fetchall()
        result = []
        for row in rows:
            cap = Capability.model_validate_json(unseal(row["policy"]))
            result.append({"id": cap.id, "job_key": cap.job_key, "employer": cap.employer, "domains": cap.domains,
                           "operations": sorted(cap.operations), "expires_at": cap.expires_at, "revoked": bool(row["revoked"])})
        return result

    @staticmethod
    def _revoke_for_cap(db, identity: str) -> None:
        db.execute("""UPDATE live_owner_grants SET revoked=1 WHERE app IN (SELECT id FROM live_applications WHERE capability=?)
            OR (app IS NULL AND batch IN (SELECT batch FROM live_applications WHERE capability=?))""", (identity, identity))

    def revoke_capability(self, identity: str) -> None:
        with self.store.connect(write=True) as db:
            if not db.execute("UPDATE live_capabilities SET revoked=1 WHERE id=?", (identity,)).rowcount:
                raise LiveBlocked("Tenant capability does not exist")
            self._revoke_for_cap(db, identity)

    def enqueue(self, urls: list[str], scope: Scope, batch: UUID | None = None) -> list[dict]:
        if scope not in WRITES | {Scope.LIVE_PREPARE} or not 1 <= len(urls) <= 1000:
            raise ValueError("Choose a live preparation or submission scope for 1–1000 posting URLs")
        items = [sanitize(url) for url in urls]
        batch_id = str(batch or uuid4())
        outcomes = []
        with self.store.connect(write=True) as db:
            active = [Capability.model_validate_json(unseal(row[0])) for row in db.execute("SELECT policy FROM live_capabilities WHERE revoked=0")]
            for url in items:
                matches = [candidate for candidate in active if url in {candidate.listing_url, candidate.form_url}]
                if len(matches) != 1:
                    outcomes.append({"result": "blocked", "reason": "no-unique-permitted-tenant-contract-use-manual-handoff"})
                    continue
                cap = matches[0]
                if cap.expires_at <= utcnow() or scope not in cap.operations:
                    outcomes.append({"result": "blocked", "reason": "requested-scope-not-covered-by-current-tenant-permission", "capability": cap.id})
                    continue
                existing = db.execute("SELECT id,batch,scope,state FROM live_applications WHERE fingerprint=?", (cap.job_key,)).fetchone()
                if existing:
                    outcomes.append({"result": "duplicate", **dict(existing)})
                    continue
                app = str(uuid4())
                db.execute("""INSERT INTO live_applications(id,fingerprint,capability,batch,url,scope,state,updated)
                    VALUES(?,?,?,?,?,?,?,?)""", (app, cap.job_key, cap.id, batch_id, cap.listing_url, scope, State.QUEUED, utcnow().isoformat()))
                self._set(db, app, State.QUEUED, "owner-queued")
                outcomes.append({"result": "queued", "id": app, "batch": batch_id, "scope": scope})
        return outcomes

    def list(self, batch: str | None = None, app: str | None = None) -> list[dict]:
        with self.store.connect() as db:
            rows = db.execute("""SELECT id,fingerprint,batch,capability,url,scope,state,reason,updated,manifest
                FROM live_applications WHERE (? IS NULL OR batch=?) AND (? IS NULL OR id=?) ORDER BY rowid""", (batch, batch, app, app))
            return [dict(row) for row in rows]

    def get(self, app: str) -> dict:
        rows = self.list(app=app)
        if not rows:
            raise Conflict("Live application does not exist")
        return rows[0]

    def context(self, app: str) -> tuple[dict, Capability]:
        current = self.get(app)
        with self.store.connect() as db:
            return current, self._cap(db, current["capability"])

    def fail(self, app: str, state: State, reason: str) -> None:
        with self.store.connect(write=True) as db:
            row = db.execute("SELECT state FROM live_applications WHERE id=?", (app,)).fetchone()
            if row and (row["state"] not in FINAL or (state == State.SUBMISSION_AMBIGUOUS and row["state"] == State.SUBMISSION_IN_PROGRESS)):
                if state in {State.BLOCKED, State.HUMAN_INPUT_REQUIRED, State.CLOSED, State.INELIGIBLE}:
                    self._invalidate(db, app)
                self._set(db, app, state, reason)

    @staticmethod
    def _invalidate(db, app: str) -> None:
        db.execute("UPDATE live_owner_grants SET revoked=1 WHERE app=?", (app,))
        batch = db.execute("SELECT batch FROM live_applications WHERE id=?", (app,)).fetchone()[0]
        grants = db.execute("SELECT id,scopes FROM live_owner_grants WHERE app IS NULL AND batch=? AND revoked=0", (batch,)).fetchall()
        for grant in grants:
            scopes = json.loads(unseal(grant["scopes"]))
            if scopes["approved"].pop(app, None) is not None:
                db.execute("UPDATE live_owner_grants SET scopes=?,revoked=? WHERE id=?",
                           (seal(json.dumps(scopes).encode()), not scopes["approved"], grant["id"]))

    def change_scope(self, app: str, scope: Scope) -> None:
        if scope not in WRITES | {Scope.LIVE_PREPARE}:
            raise LiveBlocked("Choose a live form execution scope")
        with self.store.connect(write=True) as db:
            row = db.execute("SELECT state,capability FROM live_applications WHERE id=?", (app,)).fetchone()
            if not row or row["state"] in FINAL:
                raise LiveBlocked("Scope can change only before any live admission")
            cap = self._cap(db, row["capability"])
            cap.check(scope)
            self._invalidate(db, app)
            db.execute("UPDATE live_applications SET scope=?,manifest=NULL,prepared=NULL WHERE id=?", (scope, app))
            self._set(db, app, State.QUEUED, "live-scope-changed-prepare-again")

    def operator_state(self, app: str, *, cancel: bool) -> None:
        with self.store.connect(write=True) as db:
            row = db.execute("SELECT state,capability FROM live_applications WHERE id=?", (app,)).fetchone()
            if not row or row["state"] in FINAL:
                raise LiveBlocked("Reserved, completed or cancelled live applications cannot be reopened")
            if not cancel:
                self._cap(db, row["capability"]).check(Scope.LIVE_PREPARE)
            self._invalidate(db, app)
            db.execute("UPDATE live_applications SET manifest=NULL,prepared=NULL WHERE id=?", (app,))
            self._set(db, app, State.CANCELLED if cancel else State.QUEUED, "operator-cancelled" if cancel else "operator-requeued-for-preparation")

    def save(self, app: str, manifest: Manifest) -> None:
        with self.store.connect(write=True) as db:
            row = db.execute("SELECT state,manifest FROM live_applications WHERE id=?", (app,)).fetchone()
            if not row or row["state"] in FINAL:
                raise LiveBlocked("A reserved or completed live attempt cannot be prepared again")
            digest = manifest.digest()
            if row["manifest"] and row["manifest"] != digest:
                self._invalidate(db, app)
            db.execute("UPDATE live_applications SET manifest=?,prepared=? WHERE id=?",
                       (digest, seal(manifest.model_dump_json().encode()), app))
            self._set(db, app, State.APPROVAL_REQUIRED, "prepared-local-review-required")

    def review(self, app: str) -> Manifest:
        with self.store.connect() as db:
            row = db.execute("SELECT prepared FROM live_applications WHERE id=?", (app,)).fetchone()
        if not row or not row["prepared"]:
            raise LiveBlocked("Prepare the application before reviewing its values")
        return Manifest.model_validate_json(unseal(row["prepared"]))

    def approve(self, app: str, reviewed: str) -> str:
        grant = str(uuid4())
        with self.store.connect(write=True) as db:
            row = db.execute("SELECT * FROM live_applications WHERE id=?", (app,)).fetchone()
            if (not row or row["scope"] != Scope.LIVE_SUPERVISED_SUBMIT or row["state"] != State.APPROVAL_REQUIRED
                    or not row["manifest"] or row["manifest"] != reviewed or not row["prepared"]):
                raise LiveBlocked("Supervised approval requires the exact currently reviewed manifest digest and submit scope")
            cap = self._cap(db, row["capability"])
            cap.check(Scope.LIVE_SUPERVISED_SUBMIT)
            manifest = Manifest.model_validate_json(unseal(row["prepared"]))
            if manifest.capability_digest != cap.digest():
                raise LiveBlocked("Tenant permission changed. Prepare and review the application again")
            now = utcnow()
            db.execute("UPDATE live_owner_grants SET revoked=1 WHERE app=?", (app,))
            db.execute("INSERT INTO live_owner_grants VALUES(?,?,?,?,?,?,1,0)",
                       (grant, app, row["batch"], seal(json.dumps({app: reviewed}).encode()), now.isoformat(),
                        min(cap.expires_at, now + timedelta(minutes=30)).isoformat()))
        return grant

    def approve_batch(self, policy: OwnerPolicy, reviewed: dict[str, str]) -> dict:
        if policy.expires_at <= utcnow() or not reviewed:
            raise LiveBlocked("Batch consent requires future expiration and explicit reviewed manifests")
        grant = str(uuid4())
        approved = {}
        with self.store.connect(write=True) as db:
            for app, expected_digest in reviewed.items():
                row = db.execute("SELECT * FROM live_applications WHERE id=? AND batch=?", (app, str(policy.batch))).fetchone()
                if (not row or row["scope"] != Scope.LIVE_BATCH_AUTHORIZED or row["state"] != State.APPROVAL_REQUIRED
                        or row["manifest"] != expected_digest or not row["prepared"]):
                    continue
                try:
                    cap = self._cap(db, row["capability"])
                    cap.check(Scope.LIVE_BATCH_AUTHORIZED)
                except LiveBlocked:
                    continue
                manifest = Manifest.model_validate_json(unseal(row["prepared"]))
                if self._matches(policy, manifest, cap):
                    approved[app] = expected_digest
            if not approved:
                raise LiveBlocked("No reviewed application is eligible under this standing authorization")
            db.execute("UPDATE live_owner_grants SET revoked=1 WHERE app IS NULL AND batch=?", (str(policy.batch),))
            db.execute("INSERT INTO live_owner_grants VALUES(?,NULL,?,?,?,?,?,0)",
                       (grant, str(policy.batch), seal(json.dumps({"policy": policy.model_dump(mode="json"), "approved": approved}).encode()),
                        utcnow().isoformat(), policy.expires_at.isoformat(), policy.max_count))
        return {"grant": grant, "approved": sorted(approved), "remaining_for_review": sorted(set(reviewed) - approved.keys())}

    @staticmethod
    def _matches(policy: OwnerPolicy, manifest: Manifest, cap: Capability) -> bool:
        return (policy.expires_at > utcnow() and manifest.destination in policy.destinations and cap.role in policy.roles
                and manifest.capability_digest == cap.digest() and manifest.profile_revision == policy.candidate_revision
                and manifest.resume_id in policy.resumes and manifest.match.score >= policy.minimum_score
                and not manifest.match.hard_failures and not manifest.match.hard_unknown
                and {answer.category for answer in manifest.answers} <= policy.categories)

    def revoke_grant(self, grant: str) -> None:
        with self.store.connect(write=True) as db:
            if not db.execute("UPDATE live_owner_grants SET revoked=1 WHERE id=?", (grant,)).rowcount:
                raise LiveBlocked("Live owner grant does not exist")

    def admit(self, app: str, current: Manifest) -> str:
        """Durable at-most-once admission, immediately before the one outbound POST."""
        from .applicant_ledger import foreign_attempt

        with self.store.connect(write=True) as db:
            row = db.execute("SELECT * FROM live_applications WHERE id=?", (app,)).fetchone()
            if self.store._stopped(db) or not row or row["state"] != State.APPROVAL_REQUIRED or row["scope"] not in WRITES:
                raise LiveBlocked("Live submission is paused, already attempted, unprepared or outside its scope")
            cap = self._cap(db, row["capability"])
            cap.check(Scope(row["scope"]))
            if any(foreign_attempt(db, table, cap.job_key, (cap.listing_url, cap.form_url)) for table in ("browser_attempts", "mail_attempts")):
                raise LiveBlocked("A browser or reported manual attempt already exists for this application")
            revision = db.execute("SELECT MAX(revision) FROM profiles WHERE synthetic=0").fetchone()[0]
            asset = db.execute("SELECT checksum FROM assets WHERE id=? AND synthetic=0", (str(current.resume_id),)).fetchone()
            if (current.digest() != row["manifest"] or current.job.key != row["fingerprint"] or current.form_url != cap.form_url
                    or current.destination != cap.submit_url or current.capability_digest != cap.digest()
                    or revision != current.profile_revision or not asset or asset[0] != current.resume_sha256
                    or current.match.hard_failures or current.match.hard_unknown):
                raise LiveBlocked("Application material changed. Prepare and approve it again")
            for grant in db.execute("SELECT * FROM live_owner_grants WHERE batch=? AND revoked=0 AND remaining>0 ORDER BY rowid", (row["batch"],)):
                if datetime.fromisoformat(grant["expires"]) <= utcnow():
                    continue
                scope = json.loads(unseal(grant["scopes"]))
                if row["scope"] == Scope.LIVE_SUPERVISED_SUBMIT:
                    allowed = grant["app"] == app and scope.get(app) == current.digest()
                else:
                    allowed = (grant["app"] is None and scope["approved"].get(app) == current.digest()
                               and self._matches(OwnerPolicy.model_validate(scope["policy"]), current, cap))
                if allowed:
                    attempt = str(uuid4())
                    admitted = utcnow()
                    retention = db.execute("SELECT value FROM settings WHERE id='live-retention-days'").fetchone()
                    expires = admitted + timedelta(days=int(retention[0]) if retention else 30)
                    db.execute("UPDATE live_owner_grants SET remaining=remaining-1 WHERE id=?", (grant["id"],))
                    db.execute("INSERT INTO live_attempts(id,app,grant_id,admitted,destination,evidence_expires) VALUES(?,?,?,?,?,?)",
                               (attempt, app, grant["id"], admitted.isoformat(), current.destination, expires.isoformat()))
                    self._set(db, app, State.SUBMISSION_IN_PROGRESS, "admitted-once-at-outbound-boundary")
                    return attempt
        raise LiveBlocked("No current owner grant permits this exact application and transfer")

    def finalize(self, app: str, attempt: str, evidence: Evidence | None, *, ambiguous: bool = False) -> None:
        with self.store.connect(write=True) as db:
            row = db.execute("SELECT state,fingerprint FROM live_applications WHERE id=?", (app,)).fetchone()
            found = db.execute("SELECT destination FROM live_attempts WHERE id=? AND app=?", (attempt, app)).fetchone()
            if not row or not found or row["state"] != State.SUBMISSION_IN_PROGRESS:
                raise Conflict("No pending live attempt matches this outcome")
            verified = bool(evidence and evidence.reference and evidence.job_key == row["fingerprint"]
                            and evidence.destination == found["destination"] and evidence.http_status in {200, 201})
            if evidence:
                db.execute("UPDATE live_attempts SET evidence=? WHERE id=?", (seal(evidence.model_dump_json().encode()), attempt))
            state = State.SUBMISSION_VERIFIED if verified else State.SUBMISSION_AMBIGUOUS if ambiguous else State.SUBMITTED_UNVERIFIED
            self._set(db, app, state, "tenant-job-bound-reference" if verified else "no-independent-live-confirmation")

    def recover(self) -> None:
        with self.store.connect(write=True) as db:
            rows = db.execute("SELECT id FROM live_applications WHERE state=?", (State.SUBMISSION_IN_PROGRESS,)).fetchall()
            for row in rows:
                self._set(db, row[0], State.SUBMISSION_AMBIGUOUS, "interrupted-after-admission-never-retry")

    def report(self, app: str) -> dict[str, Any]:
        row = self.get(app)
        with self.store.connect() as db:
            receipt = db.execute("SELECT a.*,g.approved FROM live_attempts a JOIN live_owner_grants g ON a.grant_id=g.id WHERE a.app=?", (app,)).fetchone()
            events = [dict(event) for event in db.execute("SELECT state,reason,occurred FROM live_events WHERE app=? ORDER BY seq", (app,))]
        row["events"] = events
        if receipt:
            row["attempt"] = {k: receipt[k] for k in ("id", "grant_id", "admitted", "approved", "destination")}
            usable = receipt["evidence"] and datetime.fromisoformat(receipt["evidence_expires"]) > utcnow()
            row["evidence"] = json.loads(unseal(receipt["evidence"])) if usable else None
        return row
