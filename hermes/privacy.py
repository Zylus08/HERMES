"""Classified operator diagnostics and retention controls for live records."""

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from .live_ledger import LiveLedger
from .models import State, utcnow
from .security import seal, unseal
from .store import Store


PATTERNS = {
    "authorization": re.compile(r"\b(Bearer|Basic)\s+[A-Za-z0-9_.+/=-]{8,}", re.I),
    "api-key": re.compile(r"\b(?:sk-(?:proj-)?[A-Za-z0-9_-]{12,}|AKIA[A-Z0-9]{16}|gh[pousr]_[A-Za-z0-9]{12,}|AIza[A-Za-z0-9_-]{20,})\b"),
    "secret-parameter": re.compile(r"\b(?:password|passwd|secret|token|api[_-]?key|signature|cookie|session[_-]?id)\s*[:=]\s*(?:\"[^\"\r\n]*\"|'[^'\r\n]*'|[^\s,;&]+)", re.I),
    "jwt": re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\b"),
    "url-credentials": re.compile(r"https?://[^/\s]+@", re.I),
    "email": re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", re.I),
}


def redact(message: str) -> str:
    for category, pattern in PATTERNS.items():
        message = pattern.sub(f"[redacted {category}]", message)
    return message


def inspect_log(path: Path) -> dict[str, int]:
    with path.open("rb") as source:
        payload = source.read(2 * 1024 * 1024 + 1)
    if len(payload) > 2 * 1024 * 1024:
        raise ValueError("Choose a diagnostic file no larger than 2 MiB")
    text = payload.decode("utf-8-sig", errors="replace")
    return {name: len(pattern.findall(text)) for name, pattern in PATTERNS.items()}


def retention(store: Store, days: int | None = None) -> dict[str, int]:
    if days is not None and not 1 <= days <= 365:
        raise ValueError("Live evidence retention must be 1–365 days")
    LiveLedger(store)
    with store.connect(write=True) as db:
        if days is not None:
            db.execute("INSERT OR REPLACE INTO settings VALUES('live-retention-days',?)", (str(days),))
        saved = db.execute("SELECT value FROM settings WHERE id='live-retention-days'").fetchone()
    return {"live_receipt_days": int(saved[0]) if saved else 30}


def _checkpoint(store: Store) -> bool:
    with store.connect() as db:
        return db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0


def prune(store: Store) -> dict:
    LiveLedger(store)
    now = utcnow()
    with store.worker():
        with store.connect(write=True) as db:
            db.execute("PRAGMA secure_delete=ON")
            expired = db.execute("SELECT app,evidence IS NOT NULL AS receipt FROM live_attempts WHERE evidence_expires<=?", (now.isoformat(),)).fetchall()
            for row in expired:
                db.execute("UPDATE live_attempts SET evidence=NULL,evidence_expires=NULL WHERE app=?", (row["app"],))
                db.execute("UPDATE live_applications SET prepared=NULL,manifest=NULL WHERE id=?", (row["app"],))
            sessions = db.execute("SELECT id,value FROM settings WHERE id LIKE 'm4-session:%' OR id LIKE 'm47-session:%'").fetchall()
            stale = [row["id"] for row in sessions if datetime.fromisoformat(json.loads(unseal(row["value"]))["expires"]) <= now]
            db.executemany("DELETE FROM settings WHERE id=?", ((item,) for item in stale))
            browser_count = 0
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='browser_attempts'").fetchone():
                retention = db.execute("SELECT value FROM settings WHERE id='live-retention-days'").fetchone()
                cutoff = (now - timedelta(days=int(retention[0]) if retention else 30)).isoformat()
                browser_attempts = db.execute("SELECT app FROM browser_attempts WHERE evidence IS NOT NULL AND admitted<=?", (cutoff,)).fetchall()
                browser_count = len(browser_attempts)
                for row in browser_attempts:
                    db.execute("UPDATE browser_attempts SET evidence=NULL WHERE app=?", (row["app"],))
                    db.execute("UPDATE applicant_jobs SET draft=NULL,digest=NULL WHERE id=?", (row["app"],))
        return {"expired_live_evidence": sum(row["receipt"] for row in expired), "expired_live_manifests": len(expired),
                "expired_browser_evidence": browser_count, "expired_sessions": len(stale), "wal_checkpoint_completed": _checkpoint(store)}


def delete_owner_data(store: Store) -> dict:
    LiveLedger(store)
    with store.worker(scope="nexus"), store.worker():
        with store.connect(write=True) as db:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("DELETE FROM profiles WHERE synthetic=0")
            db.execute("DELETE FROM assets WHERE synthetic=0")
            db.execute("DELETE FROM staging")
            db.execute("DELETE FROM settings WHERE id IN ('owner-preferences','owner-provider-configuration') OR id LIKE 'm4-session:%' OR id LIKE 'm47-session:%' OR id LIKE 'm6-intervention:%' OR id LIKE 'm6-draft:%'")
            db.execute("DELETE FROM settings WHERE id LIKE 'm7:%' OR id LIKE 'm8:%'")
            db.execute("DELETE FROM settings WHERE id LIKE 'm9:%' OR id LIKE 'nexus:%'")
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='axon_sources'").fetchone():
                db.execute("DELETE FROM axon_opportunities")
                db.execute("DELETE FROM axon_sources")
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='nexus_tasks'").fetchone():
                db.execute("""UPDATE nexus_tasks SET payload=NULL,output=NULL,error=NULL,cancel=1,
                    status=CASE WHEN status='queued' THEN 'cancelled' ELSE status END""")
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mail_messages'").fetchone():
                db.execute("DELETE FROM mail_associations")
                db.execute("DELETE FROM mail_messages")
                db.execute("DELETE FROM recruitment_events")
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mail_outbox'").fetchone():
                db.execute("DELETE FROM gmail_drafts")
                db.execute("DELETE FROM mail_grants")
                db.execute("UPDATE mail_outbox SET record=NULL,receipt=NULL,state=CASE WHEN state='SEND_ADMITTED' THEN 'SEND_AMBIGUOUS' ELSE state END")
            db.execute("UPDATE live_owner_grants SET revoked=1,scopes=?", (seal(b"{}"),))
            db.execute("UPDATE live_attempts SET evidence=NULL")
            db.execute("UPDATE live_applications SET prepared=NULL,manifest=NULL")
            db.execute("UPDATE live_applications SET state=?,reason=? WHERE state=?", (State.SUBMISSION_AMBIGUOUS,
                       "owner-data-deleted-after-admission-never-retry", State.SUBMISSION_IN_PROGRESS))
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='browser_attempts'").fetchone():
                db.execute("DELETE FROM applicant_grants")
                db.execute("UPDATE applicant_jobs SET checklist=?,draft=NULL,digest=NULL", (seal(b'{"owner_private_data_deleted":true}'),))
                db.execute("UPDATE applicant_manual SET evidence=?", (seal(b'{"state":"OWNER_REPORTED","reference_deleted":true}'),))
                db.execute("UPDATE browser_attempts SET evidence=NULL")
                db.execute("UPDATE applicant_jobs SET state=?,reason=? WHERE state=?", (State.SUBMISSION_AMBIGUOUS,
                           "owner-data-deleted-after-browser-admission-never-retry", State.SUBMISSION_IN_PROGRESS))
        return {"owner_private_data_deleted": True, "duplicate_tombstones_kept": True,
                "wal_checkpoint_completed": _checkpoint(store)}
