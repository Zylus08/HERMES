"""Process-local timing for Nexus jobs. No request or response data is retained."""

from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
from time import monotonic

from .models import utcnow


def milliseconds(seconds):
    return round(max(0, seconds) * 1000, 3)


class OperationTrace:
    def __init__(self, queued_at):
        self.lock = Lock()
        self.started = utcnow()
        self.queue_wait = milliseconds((self.started - queued_at).total_seconds())
        self.start = self.changed = monotonic()
        self.operation = "starting"
        self.operation_started_at = self.started.isoformat()
        self.browser = None
        self.admission = "not-observed"
        self.confirmation = "not-observed"
        self.database = []
        self.database_completed = 0
        self.database_seconds = 0.0
        self.finished = None

    def update(self, **changes):
        with self.lock:
            for key, value in changes.items():
                setattr(self, key, value)
            if "operation" in changes:
                self.changed = monotonic()

    def snapshot(self):
        with self.lock:
            now = monotonic()
            end = self.finished or now
            return {"started_at": self.started.isoformat(), "queue_wait_ms": self.queue_wait,
                    "elapsed_ms": milliseconds(end - self.start), "operation": self.operation,
                    "operation_started_at": self.operation_started_at,
                    "operation_elapsed_ms": milliseconds(end - self.changed),
                    "database_completed": self.database_completed,
                    "database_total_ms": milliseconds(self.database_seconds),
                    "database_current_ms": [{"operation": kind, "elapsed_ms": milliseconds(now - start)}
                                            for kind, start in self.database],
                    "browser_progress": self.browser, "external_admission": self.admission,
                    "confirmation": self.confirmation}


current = ContextVar("nexus_operation_trace", default=None)


def mark(**changes):
    trace = current.get()
    if trace is not None:
        if "operation" in changes:
            changes["operation_started_at"] = utcnow().isoformat()
        trace.update(**changes)


@contextmanager
def trace_database(write):
    trace = current.get()
    if trace is None:
        yield
        return
    operation = ("write-transaction" if write else "read-connection", monotonic())
    with trace.lock:
        trace.database.append(operation)
    try:
        yield
    finally:
        with trace.lock:
            trace.database.remove(operation)
            trace.database_completed += 1
            trace.database_seconds += monotonic() - operation[1]
