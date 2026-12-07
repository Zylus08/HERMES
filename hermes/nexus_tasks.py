"""Single-worker durable local jobs with explicit stop and interruption semantics."""

from __future__ import annotations

import logging
from collections.abc import Callable
from threading import Event, Thread
from uuid import uuid4

from fastapi.encoders import jsonable_encoder

from .axon import _decode, _encode
from .models import utcnow
from .privacy import redact
from .store import Conflict, Store

LOG = logging.getLogger("hermes.nexus")
# Only these operations can be re-run explicitly after an interruption.
READ_REPEATABLE = {"intake-stage", "discovery-company", "discovery-alternatives",
                   "discovery-refresh", "mail-sync", "applications-prepare", "application-inspect"}
EXTERNAL = {"application-fill", "application-submit", "applications-execute", "mail-send", "mail-publish",
            "gmail-connect", "gmail-disconnect"}


class Cancelled(RuntimeError):
    pass


class RejectedAction(Conflict):
    """Scope validation failed before any external action could be attempted."""


class TaskQueue:
    def __init__(self, store: Store, handler: Callable):
        self.store, self.handler = store, handler
        self.wake, self.stop = Event(), Event()
        self.thread: Thread | None = None
        with self.store.connect(write=True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS nexus_tasks (
              id TEXT PRIMARY KEY, action TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL,
              status TEXT NOT NULL, progress INTEGER NOT NULL, operation TEXT NOT NULL,
              payload BLOB, output BLOB, error TEXT, cancel INTEGER NOT NULL DEFAULT 0)""")

    def submit(self, action: str, payload: dict) -> dict:
        if self.store.stopped() and action in EXTERNAL:
            raise Conflict("Emergency stop is active")
        now, identity = utcnow().isoformat(), str(uuid4())
        with self.store.connect(write=True) as db:
            active = db.execute("SELECT COUNT(*) FROM nexus_tasks WHERE status IN ('queued','running')").fetchone()[0]
            if active >= 30:
                raise Conflict("The local queue is full")
            db.execute("INSERT INTO nexus_tasks VALUES(?,?,?,?, 'queued', 0, 'Waiting for worker', ?, NULL, NULL, 0)",
                       (identity, action, now, now, _encode(payload)))
        self.wake.set()
        return self.get(identity)

    @staticmethod
    def _public(row, *, details=False):
        item = {key: row[key] for key in ("id", "action", "created", "updated", "status", "progress", "operation", "error")}
        item["retryable"] = row["status"] in {"failed", "interrupted"} and row["action"] in READ_REPEATABLE and row["payload"] is not None
        if details:
            item["result"] = _decode(row["output"]) if row["output"] else None
        return item

    def get(self, identity: str):
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM nexus_tasks WHERE id=?", (identity,)).fetchone()
        if not row:
            raise Conflict("Local task does not exist")
        return self._public(row, details=True)

    def history(self):
        with self.store.connect() as db:
            return [self._public(row) for row in db.execute("SELECT * FROM nexus_tasks ORDER BY created DESC LIMIT 100")]

    def retry(self, identity: str):
        if not self.get(identity)["retryable"]:
            raise Conflict("This task requires independent review and cannot be retried")
        with self.store.connect() as db:
            row = db.execute("SELECT action,payload FROM nexus_tasks WHERE id=?", (identity,)).fetchone()
        return self.submit(row["action"], _decode(row["payload"]))

    def cancel(self, identity: str):
        with self.store.connect(write=True) as db:
            row = db.execute("SELECT status,action FROM nexus_tasks WHERE id=?", (identity,)).fetchone()
            if not row or row["status"] not in {"queued", "running"} or row["status"] == "running" and row["action"] in EXTERNAL:
                raise Conflict("A running external action must finish or be reconciled")
            db.execute("""UPDATE nexus_tasks SET cancel=1, updated=?,
              status=CASE WHEN status='queued' THEN 'cancelled' ELSE status END,
              operation=CASE WHEN status='queued' THEN 'Cancelled' ELSE 'Cancellation requested' END,
              payload=CASE WHEN status='queued' THEN NULL ELSE payload END WHERE id=?""", (utcnow().isoformat(), identity))
        return self.get(identity)

    def _checkpoint(self, identity, progress, operation):
        with self.store.connect(write=True) as db:
            if db.execute("SELECT cancel FROM nexus_tasks WHERE id=?", (identity,)).fetchone()[0] or self.stop.is_set():
                raise Cancelled
            db.execute("UPDATE nexus_tasks SET progress=?,operation=?,updated=? WHERE id=?",
                       (progress, operation, utcnow().isoformat(), identity))

    def recover(self):
        with self.store.connect(write=True) as db:
            for row in db.execute("SELECT id,action,cancel FROM nexus_tasks WHERE status='running'").fetchall():
                external = row["action"] in EXTERNAL
                state = "needs-reconciliation" if external else "cancelled" if row["cancel"] else "interrupted"
                db.execute("""UPDATE nexus_tasks SET status=?, updated=?, operation=?,error=?,
                    payload=CASE WHEN ? THEN payload ELSE NULL END WHERE id=?""",
                           (state, utcnow().isoformat(), "Worker restarted",
                            "Check the operation ledger before taking any additional action" if external else None,
                            int(row["action"] in READ_REPEATABLE and not row["cancel"]), row["id"]))

    def _claim(self):
        with self.store.connect(write=True) as db:
            row = db.execute("SELECT * FROM nexus_tasks WHERE status='queued' ORDER BY created LIMIT 1").fetchone()
            if row:
                db.execute("UPDATE nexus_tasks SET status='running',progress=5,operation='Starting',updated=? WHERE id=?",
                           (utcnow().isoformat(), row["id"]))
        return row

    def _work(self, row):
        identity, action = row["id"], row["action"]
        error = None
        output = None
        status = "complete"
        try:
            self._checkpoint(identity, 10, "Validating scope")
            if action in EXTERNAL and self.store.stopped():
                raise Conflict("Emergency stop is active")
            result = self.handler(action, _decode(row["payload"]), lambda percent, label: self._checkpoint(identity, percent, label))
            output = _encode(jsonable_encoder(result))
        except Cancelled:
            status = "cancelled"
        except RejectedAction as exc:
            status, error = "failed", str(exc)
        except (ValueError, Conflict, RuntimeError) as exc:
            status = "needs-reconciliation" if action in {"application-submit", "applications-execute", "mail-send", "mail-publish"} else "failed"
            error = redact(str(exc))[:400]
        except Exception:
            LOG.error("Unhandled task failure for %s", action)
            status = "needs-reconciliation" if action in EXTERNAL else "failed"
            error = "Unexpected local task error"
        with self.store.connect(write=True) as db:
            if db.execute("SELECT payload FROM nexus_tasks WHERE id=?", (identity,)).fetchone()[0] is None:
                output, error = None, None
            db.execute("""UPDATE nexus_tasks SET status=?,progress=100,updated=?,operation=?,output=?,error=?,
                          payload=CASE WHEN ? THEN payload ELSE NULL END WHERE id=?""",
                       (status, utcnow().isoformat(), "Finished" if status == "complete" else status.replace("-", " ").capitalize(),
                        output, error, int(status == "failed" and action in READ_REPEATABLE), identity))
            db.execute("""DELETE FROM nexus_tasks WHERE id IN
                          (SELECT id FROM nexus_tasks WHERE status NOT IN ('queued','running')
                           ORDER BY created DESC LIMIT -1 OFFSET 250)""")

    def start(self):
        self.recover()
        self.stop.clear()

        def loop():
            while not self.stop.is_set():
                row = self._claim()
                if row:
                    self._work(row)
                else:
                    self.wake.wait(0.5)
                    self.wake.clear()

        self.thread = Thread(target=loop, name="hermes-nexus-worker", daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        self.wake.set()
        if self.thread:
            self.thread.join(timeout=4)
