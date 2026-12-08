"""Durable applicant plans, exact approvals, encrypted sessions and separate receipt evidence."""

import json
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from .applicant_policy import BrowserBlocked, BrowserManifest, BrowserPermission, Level
from .models import CandidateProfile, State, utcnow
from .privacy import redact
from .resolver import sanitize
from .security import seal, sha256, unseal
from .store import Store
from .task_diagnostics import mark


SESSION_PREFIX = "m47-session:"
FINAL = {
    State.SUBMISSION_VERIFIED, State.SUBMITTED_UNVERIFIED, State.SUBMISSION_AMBIGUOUS, State.SUBMISSION_IN_PROGRESS, State.CANCELLED,
}
EXECUTION_BLOCKED = FINAL | {State.CLOSED, State.INELIGIBLE}
SCHEMA = (
    "CREATE TABLE IF NOT EXISTS browser_permissions(id TEXT PRIMARY KEY, job_key TEXT UNIQUE, record BLOB NOT NULL, revoked INTEGER NOT NULL DEFAULT 0)",
    """CREATE TABLE IF NOT EXISTS applicant_jobs(id TEXT PRIMARY KEY, batch TEXT NOT NULL, canonical TEXT UNIQUE NOT NULL, url TEXT NOT NULL,
       permission TEXT, level TEXT NOT NULL, state TEXT NOT NULL, reason TEXT NOT NULL, checklist BLOB NOT NULL, draft BLOB, digest TEXT,
       FOREIGN KEY(permission) REFERENCES browser_permissions(id))""",
    """CREATE TABLE IF NOT EXISTS applicant_grants(app TEXT PRIMARY KEY REFERENCES applicant_jobs(id), digest TEXT NOT NULL,
       submit INTEGER NOT NULL, approved TEXT NOT NULL, expires TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS browser_attempts(id TEXT PRIMARY KEY, app TEXT UNIQUE REFERENCES applicant_jobs(id), canonical TEXT UNIQUE,
       destination TEXT NOT NULL, admitted TEXT NOT NULL, evidence BLOB)""",
    "CREATE TABLE IF NOT EXISTS applicant_events(seq INTEGER PRIMARY KEY, app TEXT REFERENCES applicant_jobs(id), state TEXT NOT NULL, reason TEXT NOT NULL, occurred TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS applicant_events_latest ON applicant_events(app, occurred DESC)",
    "CREATE INDEX IF NOT EXISTS applicant_jobs_state ON applicant_jobs(state)",
    "CREATE TABLE IF NOT EXISTS applicant_manual(app TEXT PRIMARY KEY REFERENCES applicant_jobs(id), evidence BLOB NOT NULL)",
)


def foreign_attempt(db, table: str, canonical: str, urls: tuple[str, ...]) -> bool:
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
        return False
    if table == "browser_attempts":
        rows = db.execute("""SELECT b.canonical,j.url FROM browser_attempts b JOIN applicant_jobs j ON b.app=j.id
                           UNION SELECT j.canonical,j.url FROM applicant_manual m JOIN applicant_jobs j ON m.app=j.id""")
    elif table == "live_attempts":
        rows = db.execute("SELECT l.fingerprint AS canonical,l.url FROM live_attempts a JOIN live_applications l ON a.app=l.id")
    elif table == "mail_attempts":
        exact = db.execute("SELECT 1 FROM mail_attempts a JOIN mail_outbox o ON a.outbox=o.id WHERE o.job_key=? AND o.kind='email-application'", (canonical,)).fetchone()
        if exact or not urls or not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mail_opportunity_aliases'").fetchone():
            return bool(exact)
        from .ingestion import normalize

        hashes = tuple({sha256(normalize(url)[1].encode()) for url in urls})
        placeholders = ",".join("?" for _ in hashes)
        return db.execute(f"SELECT 1 FROM mail_opportunity_aliases s JOIN mail_attempts a ON a.outbox=s.outbox WHERE s.url_hash IN ({placeholders})", hashes).fetchone() is not None
    else:
        raise ValueError("Unknown external attempt ledger")
    from .ingestion import normalize

    identity_urls = {normalize(url)[1] for url in urls}
    return any(row["canonical"] == canonical or (row["url"] and normalize(row["url"])[1] in identity_urls) for row in rows)


class ApplicantLedger:
    def __init__(self, store: Store):
        self.store = store
        with store.connect(write=True) as db:
            for statement in SCHEMA:
                db.execute(statement)

    @staticmethod
    def _move(db, app: str, state: State, reason: str) -> None:
        db.execute("UPDATE applicant_jobs SET state=?,reason=? WHERE id=?", (state, reason, app))
        db.execute("INSERT INTO applicant_events(app,state,reason,occurred) VALUES(?,?,?,?)", (app, state, reason, utcnow().isoformat()))

    @staticmethod
    def _permission(db, identity: str | None) -> BrowserPermission:
        row = db.execute("SELECT record FROM browser_permissions WHERE id=? AND revoked=0", (identity,)).fetchone()
        if not row:
            raise BrowserBlocked("No active browser permission is registered")
        return BrowserPermission.model_validate_json(unseal(row[0]))

    def register(self, permission: BrowserPermission) -> None:
        permission.check("inspect")
        with self.store.connect(write=True) as db:
            old = db.execute("SELECT job_key,record,revoked FROM browser_permissions WHERE id=?", (permission.id,)).fetchone()
            if old and old["job_key"] != permission.key:
                raise BrowserBlocked("Browser permission ID belongs to a different job")
            if db.execute("SELECT 1 FROM browser_permissions WHERE job_key=? AND id<>?", (permission.key, permission.id)).fetchone():
                raise BrowserBlocked("Browser job already has a registered permission record")
            db.execute("""INSERT INTO browser_permissions VALUES (?,?,?,0)
                ON CONFLICT(id) DO UPDATE SET record=excluded.record,revoked=0""",
                       (permission.id, permission.key, seal(permission.model_dump_json().encode())))
            if old and (old["revoked"] or BrowserPermission.model_validate_json(unseal(old["record"])).digest() != permission.digest()):
                self._invalidate_permission(db, permission.id)

    @staticmethod
    def _invalidate_permission(db, permission: str) -> None:
        db.execute("DELETE FROM applicant_grants WHERE app IN(SELECT id FROM applicant_jobs WHERE permission=?)", (permission,))
        db.execute("DELETE FROM settings WHERE instr(id,?)=1", (f"{SESSION_PREFIX}{permission}:",))

    def revoke(self, permission: str) -> None:
        with self.store.connect(write=True) as db:
            if not db.execute("UPDATE browser_permissions SET revoked=1 WHERE id=?", (permission,)).rowcount:
                raise BrowserBlocked("Browser permission does not exist")
            self._invalidate_permission(db, permission)

    def permissions(self) -> tuple[BrowserPermission, ...]:
        with self.store.connect() as db:
            return tuple(BrowserPermission.model_validate_json(unseal(row[0])) for row in db.execute("SELECT record FROM browser_permissions WHERE revoked=0"))

    def add(self, batch: str, canonical: str, url: str, permission: BrowserPermission | None,
            level: Level, state: State, reason: str, checklist: dict) -> dict:
        with self.store.connect(write=True) as db:
            old = db.execute("SELECT id,batch,state FROM applicant_jobs WHERE canonical=?", (canonical,)).fetchone()
            if old:
                if permission:
                    db.execute("UPDATE applicant_jobs SET permission=?,level=? WHERE id=?", (permission.id, level, old["id"]))
                return {"result": "duplicate", **dict(old)}
            app = str(uuid4())
            db.execute("""INSERT INTO applicant_jobs(id,batch,canonical,url,permission,level,state,reason,checklist)
                VALUES (?,?,?,?,?,?,?,?,?)""", (app, batch, canonical, url, permission.id if permission else None, level, state, reason,
                                                seal(json.dumps(checklist, default=str).encode())))
            self._move(db, app, state, reason)
        return {"result": "queued", "id": app, "batch": batch, "level": level, "reason": reason}

    def rows(self, batch: str | None = None, app: str | None = None) -> list[dict]:
        with self.store.connect() as db:
            return [dict(row) for row in db.execute("""SELECT id,batch,canonical,url,permission,level,state,reason,digest
                FROM applicant_jobs WHERE (? IS NULL OR batch=?) AND (? IS NULL OR id=?) ORDER BY rowid""", (batch, batch, app, app))]

    def get(self, app: str) -> dict:
        rows = self.rows(app=app)
        if not rows:
            raise BrowserBlocked("Applicant workflow item does not exist")
        return rows[0]

    def permission(self, app: str) -> BrowserPermission:
        row = self.get(app)
        with self.store.connect() as db:
            return self._permission(db, row["permission"])

    def review(self, app: str) -> dict:
        with self.store.connect() as db:
            row = db.execute("SELECT checklist,draft FROM applicant_jobs WHERE id=?", (app,)).fetchone()
        if not row:
            raise BrowserBlocked("Applicant workflow item does not exist")
        draft = BrowserManifest.model_validate_json(unseal(row["draft"])) if row["draft"] else None
        return {"application": self.get(app), "checklist": json.loads(unseal(row["checklist"])),
                "manifest": draft.model_dump(mode="json", exclude={"hidden"}) if draft else None}

    def source_association(self, app: str) -> str | None:
        with self.store.connect() as db:
            row = db.execute("SELECT checklist FROM applicant_jobs WHERE id=?", (app,)).fetchone()
        if not row:
            raise BrowserBlocked("Applicant workflow item does not exist")
        return json.loads(unseal(row["checklist"])).get("axon_association")

    def save(self, app: str, manifest: BrowserManifest) -> None:
        with self.store.connect(write=True) as db:
            row = db.execute("SELECT state,digest FROM applicant_jobs WHERE id=?", (app,)).fetchone()
            if not row or row["state"] in FINAL:
                raise BrowserBlocked("An admitted or cancelled application cannot be prepared again")
            digest = manifest.digest()
            if row["digest"] != digest:
                db.execute("DELETE FROM applicant_grants WHERE app=?", (app,))
            db.execute("UPDATE applicant_jobs SET draft=?,digest=? WHERE id=?", (seal(manifest.model_dump_json().encode()), digest, app))
            self._move(db, app, State.HUMAN_INPUT_REQUIRED if manifest.unresolved else State.APPROVAL_REQUIRED,
                       "unresolved-applicant-controls" if manifest.unresolved else "prepared-browser-manifest-review-required")

    def refresh_checklist(self, app: str, checklist: dict, *, invalidate: bool) -> None:
        with self.store.connect(write=True) as db:
            row = db.execute("SELECT state,reason FROM applicant_jobs WHERE id=?", (app,)).fetchone()
            if not row or row["state"] in FINAL:
                raise BrowserBlocked("An admitted or closed workflow cannot refresh its preparation")
            revision = db.execute("SELECT MAX(revision) FROM profiles WHERE synthetic=0").fetchone()[0] or 0
            if revision != checklist["profile_revision"]:
                raise BrowserBlocked("Candidate profile changed while preparing the application. Review the current revision")
            data = seal(json.dumps(checklist, default=str).encode())
            db.execute("UPDATE applicant_jobs SET checklist=? WHERE id=?", (data, app))
            if invalidate:
                db.execute("UPDATE applicant_jobs SET draft=NULL,digest=NULL WHERE id=?", (app,))
                db.execute("DELETE FROM applicant_grants WHERE app=?", (app,))
            if invalidate and row["reason"] != "owner-paused" and row["state"] in {
                State.APPROVAL_REQUIRED, State.FORM_COMPLETED, State.APPLICATION_PREPARED, State.HUMAN_INPUT_REQUIRED, State.JOB_EXTRACTED,
            }:
                self._move(db, app, State.APPLICATION_PREPARED if revision else State.JOB_EXTRACTED, "local-preparation-refreshed")

    def report_state(self, app: str, state: State, reason: str) -> None:
        with self.store.connect(write=True) as db:
            row = db.execute("SELECT state FROM applicant_jobs WHERE id=?", (app,)).fetchone()
            if row and row[0] not in FINAL:
                self._move(db, app, state, reason)

    def checkpoint(self, app: str, stage: str, next_action: str, *, requires: str = "none") -> None:
        with self.store.connect(write=True) as db:
            row = db.execute("SELECT state FROM applicant_jobs WHERE id=?", (app,)).fetchone()
            if row:
                db.execute("INSERT INTO applicant_events(app,state,reason,occurred) VALUES(?,?,?,?)",
                           (app, row[0], f"checkpoint:{stage}:{next_action}:{requires}", utcnow().isoformat()))

    def approve(self, app: str, digest: str, *, submit: bool) -> None:
        with self.store.connect(write=True) as db:
            row = db.execute("SELECT * FROM applicant_jobs WHERE id=?", (app,)).fetchone()
            if not row or row["state"] in EXECUTION_BLOCKED or row["reason"] == "owner-paused" or not row["draft"] or row["digest"] != digest or not digest:
                raise BrowserBlocked("Approval requires the exact current, reviewed browser manifest")
            manifest = BrowserManifest.model_validate_json(unseal(row["draft"]))
            permission = self._permission(db, row["permission"])
            permission.check("submit" if submit else "fill")
            if submit and manifest.unresolved or manifest.permission_digest != permission.digest():
                raise BrowserBlocked("Current permission and resolved controls are required for browser approval")
            now = utcnow()
            # Setting fill consent after submit consent intentionally narrows the grant.
            db.execute("INSERT OR REPLACE INTO applicant_grants VALUES(?,?,?,?,?)", (app, digest, submit, now.isoformat(),
                         min(permission.expires_at, now + timedelta(minutes=30)).isoformat()))
            self._grant(db, app, manifest, submit=submit)

    def revoke_grant(self, app: str) -> None:
        with self.store.connect(write=True) as db:
            db.execute("DELETE FROM applicant_grants WHERE app=?", (app,))

    def pause(self, app: str, enabled: bool) -> None:
        with self.store.connect(write=True) as db:
            row = db.execute("SELECT state FROM applicant_jobs WHERE id=?", (app,)).fetchone()
            if not row or row["state"] in EXECUTION_BLOCKED:
                raise BrowserBlocked("A completed or admitted app cannot be paused or resumed")
            db.execute("DELETE FROM applicant_grants WHERE app=?", (app,))
            self._move(db, app, State.BLOCKED if enabled else State.QUEUED, "owner-paused" if enabled else "owner-resumed-prepare-again")

    def cancel(self, app: str) -> None:
        with self.store.connect(write=True) as db:
            row = db.execute("SELECT state FROM applicant_jobs WHERE id=?", (app,)).fetchone()
            if not row or row["state"] in FINAL:
                raise BrowserBlocked("An admitted or completed application cannot be cancelled")
            db.execute("DELETE FROM applicant_grants WHERE app=?", (app,))
            self._move(db, app, State.CANCELLED, "owner-cancelled")

    def authorization(self, app: str) -> dict:
        with self.store.connect() as db:
            row = db.execute("SELECT draft FROM applicant_jobs WHERE id=?", (app,)).fetchone()
            if not row or not row["draft"]:
                return {"fill": False, "submit": False}
            manifest = BrowserManifest.model_validate_json(unseal(row["draft"]))
            allowed = {"fill": False, "submit": False}
            for operation in allowed:
                try:
                    self._grant(db, app, manifest, submit=operation == "submit")
                    allowed[operation] = True
                except BrowserBlocked:
                    pass
            return allowed

    def _grant(self, db, app: str, manifest: BrowserManifest, *, submit: bool) -> BrowserPermission:
        row = db.execute("SELECT * FROM applicant_jobs WHERE id=?", (app,)).fetchone()
        grant = db.execute("SELECT * FROM applicant_grants WHERE app=?", (app,)).fetchone()
        record = db.execute("SELECT revision,data FROM profiles WHERE synthetic=0 ORDER BY revision DESC LIMIT 1").fetchone()
        if (self.store._stopped(db) or not row or row["state"] in EXECUTION_BLOCKED or not grant or row["digest"] != manifest.digest()
                or grant["digest"] != manifest.digest() or datetime.fromisoformat(grant["expires"]) <= utcnow()
                or not record or record["revision"] != manifest.revision or (submit and (not grant["submit"] or bool(manifest.unresolved)))):
            raise BrowserBlocked("Current owner approval is required for this exact browser action plan")
        profile = CandidateProfile.model_validate_json(unseal(record["data"]))
        current_facts = {fact.id for fact in profile.facts if fact.current()}
        if profile.synthetic or any(item.answer and set(item.answer.facts) - current_facts for item in manifest.fields):
            raise BrowserBlocked("Reviewed applicant facts expired or changed")
        permission = self._permission(db, row["permission"])
        permission.check("submit" if submit else "fill")
        if manifest.permission_digest != permission.digest() or manifest.key != permission.key:
            raise BrowserBlocked("The reviewed browser capability changed")
        if manifest.association != json.loads(unseal(row["checklist"])).get("axon_association"):
            raise BrowserBlocked("The reviewed source association changed")
        if manifest.session_bound:
            session = db.execute("SELECT value FROM settings WHERE id=?", (f"{SESSION_PREFIX}{permission.id}:{app}",)).fetchone()
            entry = json.loads(unseal(session[0])) if session else None
            if not entry or entry["permission"] != permission.digest() or datetime.fromisoformat(entry["expires"]) <= utcnow():
                raise BrowserBlocked("The reviewed owner browser session expired or was revoked")
        if manifest.resume_id:
            asset = db.execute("SELECT checksum FROM assets WHERE id=? AND synthetic=0", (str(manifest.resume_id),)).fetchone()
            if not asset or asset[0] != manifest.resume_sha256:
                raise BrowserBlocked("The owner résumé changed")
        return permission

    def confirm_fill(self, app: str, manifest: BrowserManifest, *, submit: bool = False) -> None:
        with self.store.connect() as db:
            self._grant(db, app, manifest, submit=submit)

    def admit(self, app: str, manifest: BrowserManifest) -> str:
        with self.store.connect(write=True) as db:
            permission = self._grant(db, app, manifest, submit=True)
            if (sanitize(manifest.destination) != manifest.destination
                    or "https://" + (urlsplit(manifest.destination).hostname or "") != permission.origin
                    or foreign_attempt(db, "live_attempts", permission.key, (permission.posting_url, permission.entry_url))
                    or foreign_attempt(db, "mail_attempts", permission.key, (permission.posting_url, permission.entry_url))
                    or db.execute("SELECT 1 FROM applicant_manual WHERE app=?", (app,)).fetchone()
                    or db.execute("SELECT 1 FROM browser_attempts WHERE canonical=? OR app=?", (permission.key, app)).fetchone()):
                raise BrowserBlocked("Browser destination or duplicate-attempt check failed")
            identity = str(uuid4())
            db.execute("INSERT INTO browser_attempts VALUES(?,?,?,?,?,NULL)",
                       (identity, app, permission.key, manifest.destination, utcnow().isoformat()))
            self._move(db, app, State.SUBMISSION_IN_PROGRESS, "browser-native-packet-admitted-once")
        mark(admission="ats-request-admitted")
        return identity

    def finish(self, app: str, attempt: str, evidence: dict | None, *, ambiguous: bool) -> None:
        with self.store.connect(write=True) as db:
            row = db.execute("SELECT destination,canonical FROM browser_attempts WHERE id=? AND app=?", (attempt, app)).fetchone()
            if not row:
                raise BrowserBlocked("No matching browser attempt to reconcile")
            verified = bool(evidence and evidence.get("reference") and evidence.get("key") == row["canonical"]
                            and evidence.get("destination") == row["destination"] and evidence.get("http_status") in {200, 201})
            if evidence:
                db.execute("UPDATE browser_attempts SET evidence=? WHERE id=?", (seal(json.dumps(evidence).encode()), attempt))
            state = State.SUBMISSION_VERIFIED if verified else State.SUBMISSION_AMBIGUOUS if ambiguous else State.SUBMITTED_UNVERIFIED
            self._move(db, app, state, "browser-job-bound-tenant-reference" if verified else "missing-independent-browser-confirmation")
        mark(confirmation=state.value)

    def recover(self) -> None:
        with self.store.connect(write=True) as db:
            for row in db.execute("SELECT id FROM applicant_jobs WHERE state=?", (State.SUBMISSION_IN_PROGRESS,)).fetchall():
                self._move(db, row[0], State.SUBMISSION_AMBIGUOUS, "browser-interrupted-after-admission-no-retry")

    def manual(self, app: str, source: str, reference: str) -> None:
        self.get(app)
        clean = redact(reference.strip())
        if not clean or len(clean) > 300 or len(source) > 160:
            raise ValueError("Enter a bounded owner-provided reference and evidence description")
        with self.store.connect(write=True) as db:
            db.execute("INSERT OR REPLACE INTO applicant_manual VALUES(?,?)", (app, seal(json.dumps({"state": "OWNER_REPORTED",
                       "source": redact(source), "reference": clean, "recorded": utcnow().isoformat()}).encode())))

    def report(self, app: str) -> dict[str, Any]:
        item = self.get(app)
        with self.store.connect() as db:
            attempt = db.execute("SELECT * FROM browser_attempts WHERE app=?", (app,)).fetchone()
            manual = db.execute("SELECT evidence FROM applicant_manual WHERE app=?", (app,)).fetchone()
            retention = db.execute("SELECT value FROM settings WHERE id='live-retention-days'").fetchone()
            item["events"] = [dict(event) for event in db.execute("SELECT state,reason,occurred FROM applicant_events WHERE app=? ORDER BY seq", (app,))]
        if attempt:
            item["attempt"] = {key: attempt[key] for key in ("id", "destination", "admitted")}
            expires = datetime.fromisoformat(attempt["admitted"]) + timedelta(days=int(retention[0]) if retention else 30)
            item["evidence"] = json.loads(unseal(attempt["evidence"])) if attempt["evidence"] and expires > utcnow() else None
        if manual:
            item["owner_evidence"] = json.loads(unseal(manual[0]))
        checkpoints = [event for event in item["events"] if event["reason"].startswith("checkpoint:")]
        if checkpoints:
            latest = checkpoints[-1]
            _, stage, next_action, requires = latest["reason"].split(":", 3)
            item["checkpoint"] = {"stage": stage, "next_action": next_action, "authorization": requires,
                                  "occurred": latest["occurred"], "recovery": "reopen-reviewed-entry-and-recheck-manifest"}
        return item

    def session(self, app: str, permission: BrowserPermission) -> dict | None:
        entry = self.store.private_setting(f"{SESSION_PREFIX}{permission.id}:{app}")
        if not entry or entry["permission"] != permission.digest() or datetime.fromisoformat(entry["expires"]) <= utcnow():
            return None
        return entry["storage"]

    def revoke_session(self, app: str) -> None:
        item = self.get(app)
        with self.store.connect(write=True) as db:
            db.execute("DELETE FROM settings WHERE id=?", (f"{SESSION_PREFIX}{item['permission']}:{app}",))
            db.execute("DELETE FROM applicant_grants WHERE app=?", (app,))

    def save_session(self, app: str, permission: BrowserPermission, storage: dict) -> None:
        existing = self.session(app, permission)
        if existing == storage:
            return
        self.store.set_private_setting(f"{SESSION_PREFIX}{permission.id}:{app}", {"permission": permission.digest(),
            "expires": min(permission.expires_at, utcnow() + timedelta(minutes=permission.session_minutes)).isoformat(), "storage": storage})
