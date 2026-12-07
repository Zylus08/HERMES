"""Mailbox checkpoints, application association and recruitment lifecycle evidence."""

import json
import re
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

from pydantic import AwareDatetime, Field

from .applicant_ledger import ApplicantLedger
from .applicant_packet import private_export
from .gmail import Gmail, GmailError, google_id
from .live_ledger import LiveLedger
from .mail_intelligence import Classification, Kind, RECRUITMENT, SUSPICIOUS, classify, from_gmail
from .models import Job, Model, State, utcnow
from .provider import ClassifierProvider
from .security import RemoteUnavailable, seal, sha256, unseal
from .store import Conflict, Store


SCHEMA = (
    "CREATE TABLE IF NOT EXISTS mail_messages(account TEXT, id TEXT, thread TEXT, classification BLOB NOT NULL, PRIMARY KEY(account,id))",
    "CREATE INDEX IF NOT EXISTS mail_threads ON mail_messages(account,thread)",
    "CREATE TABLE IF NOT EXISTS mail_associations(seq INTEGER PRIMARY KEY, account TEXT, message TEXT, app TEXT, action TEXT, evidence BLOB NOT NULL)",
    "CREATE INDEX IF NOT EXISTS mail_associations_message ON mail_associations(account,message,seq)",
    "CREATE TABLE IF NOT EXISTS recruitment_events(seq INTEGER PRIMARY KEY, app TEXT, origin TEXT UNIQUE, event BLOB NOT NULL)",
)
QUERY = 'in:inbox {application recruiter assessment interview offer referral hiring internship}'


class Lifecycle(StrEnum):
    DISCOVERED = "DISCOVERED"
    ELIGIBILITY_REVIEW = "ELIGIBILITY_REVIEW"
    PREPARED = "PREPARED"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    APPLICATION_IN_PROGRESS = "APPLICATION_IN_PROGRESS"
    MANUAL_HANDOFF = "MANUAL_HANDOFF"
    SUBMITTED_UNVERIFIED = "SUBMITTED_UNVERIFIED"
    SUBMISSION_VERIFIED = "SUBMISSION_VERIFIED"
    EMPLOYER_ACKNOWLEDGED = "EMPLOYER_ACKNOWLEDGED"
    RECRUITER_CONTACTED = "RECRUITER_CONTACTED"
    RECRUITER_REPLIED = "RECRUITER_REPLIED"
    ASSESSMENT_PENDING = "ASSESSMENT_PENDING"
    ASSESSMENT_COMPLETED = "ASSESSMENT_COMPLETED"
    INTERVIEW_REQUESTED = "INTERVIEW_REQUESTED"
    INTERVIEW_SCHEDULED = "INTERVIEW_SCHEDULED"
    INTERVIEW_COMPLETED = "INTERVIEW_COMPLETED"
    WAITLISTED = "WAITLISTED"
    REJECTED = "REJECTED"
    OFFER_RECEIVED = "OFFER_RECEIVED"
    OFFER_ACCEPTED = "OFFER_ACCEPTED"
    OFFER_DECLINED = "OFFER_DECLINED"
    WITHDRAWN = "WITHDRAWN"
    CLOSED = "CLOSED"
    UNKNOWN = "UNKNOWN"


EVENTS = {
    Kind.RECEIVED: Lifecycle.EMPLOYER_ACKNOWLEDGED, Kind.CONFIRMATION: Lifecycle.EMPLOYER_ACKNOWLEDGED,
    Kind.REFERRAL: Lifecycle.EMPLOYER_ACKNOWLEDGED, Kind.REPLY: Lifecycle.RECRUITER_REPLIED,
    Kind.ASSESSMENT: Lifecycle.ASSESSMENT_PENDING, Kind.TECHNICAL: Lifecycle.ASSESSMENT_PENDING,
    Kind.INTERVIEW: Lifecycle.INTERVIEW_REQUESTED, Kind.SCHEDULING: Lifecycle.INTERVIEW_REQUESTED,
    Kind.RESCHEDULED: Lifecycle.INTERVIEW_REQUESTED, Kind.CANCELLED: Lifecycle.INTERVIEW_REQUESTED, Kind.REJECTION: Lifecycle.REJECTED,
    Kind.WAITLIST: Lifecycle.WAITLISTED, Kind.OFFER: Lifecycle.OFFER_RECEIVED, Kind.OFFER_DEADLINE: Lifecycle.OFFER_RECEIVED,
    Kind.WITHDRAWAL: Lifecycle.WITHDRAWN,
}
FINAL = {Lifecycle.REJECTED, Lifecycle.WITHDRAWN, Lifecycle.CLOSED, Lifecycle.OFFER_DECLINED, Lifecycle.OFFER_ACCEPTED}
PROGRESSION = {state: rank for rank, stage in enumerate((
    (Lifecycle.DISCOVERED, Lifecycle.ELIGIBILITY_REVIEW, Lifecycle.PREPARED, Lifecycle.APPROVAL_REQUIRED, Lifecycle.MANUAL_HANDOFF),
    (Lifecycle.APPLICATION_IN_PROGRESS, Lifecycle.SUBMITTED_UNVERIFIED, Lifecycle.SUBMISSION_VERIFIED, Lifecycle.RECRUITER_CONTACTED),
    (Lifecycle.EMPLOYER_ACKNOWLEDGED, Lifecycle.RECRUITER_REPLIED), (Lifecycle.ASSESSMENT_PENDING,), (Lifecycle.ASSESSMENT_COMPLETED,),
    (Lifecycle.INTERVIEW_REQUESTED,), (Lifecycle.INTERVIEW_SCHEDULED,), (Lifecycle.INTERVIEW_COMPLETED,), (Lifecycle.WAITLISTED,),
    (Lifecycle.OFFER_RECEIVED,), tuple(FINAL))) for state in stage}


class Target(Model):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")
    job: Job
    domains: tuple[str, ...] = ()
    contacts: tuple[str, ...] = ()
    identifiers: tuple[str, ...] = ()
    submitted: AwareDatetime | None = None
    state: Lifecycle = Lifecycle.DISCOVERED


class Association(Model):
    app: str | None = None
    candidates: tuple[str, ...] = ()
    confidence: float = 0
    reason: str
    review: bool = True


class Event(Model):
    source: str
    timestamp: AwareDatetime
    evidence: str
    previous: Lifecycle
    new: Lifecycle
    confidence: float
    reviewed: bool


def associate(message: Classification, targets: list[Target], thread_apps: set[str] | None = None) -> Association:
    if message.category in {Kind.OTHER, Kind.SUSPICIOUS}:
        return Association(reason="Unrelated or potentially unsafe communication")
    thread = thread_apps or set()
    domain = message.sender.rpartition("@")[2].casefold()
    subject = message.subject.casefold()
    identifiers = {item.casefold() for item in message.identifiers}
    scored = []
    for target in targets:
        direct = bool(identifiers.intersection(ref.casefold() for ref in target.identifiers))
        source = bool(domain) and (domain in {name.casefold() for name in target.domains} or message.sender.casefold() in {name.casefold() for name in target.contacts})
        title = target.job.role.casefold()
        role = message.role.casefold() == title if message.role else len(title) >= 6 and bool(re.search(r"(?<!\w)" + re.escape(title) + r"(?!\w)", subject))
        named = bool(message.employer and message.employer.casefold() == target.job.employer.casefold())
        linked = target.id in thread
        incompatible = bool(target.submitted and message.received < target.submitted - timedelta(minutes=15) and message.category not in {Kind.OUTREACH, Kind.REFERRAL})
        score = 10 * direct + 4 * linked + 3 * role + 2 * source + int(named)
        if score:
            # Domain-only messages and conflicting identifiers always require owner choice.
            proven = (direct or linked and role or role and source) and source and message.auth_aligned and not incompatible and not message.forwarded
            if identifiers and not direct and target.identifiers:
                proven = False
            scored.append((score, target.id, proven, len(title) if role else 0))
    scored.sort(reverse=True)
    if not scored:
        return Association(reason="No supported application evidence")
    top = scored[0]
    peers = tuple(row[1] for row in scored if row[0] >= max(2, top[0] - 2)) or (top[1],)
    if len(scored) > 1 and top[0] == scored[1][0]:
        if top[0] >= 10 or not top[3] or top[3] == scored[1][3]:
            return Association(candidates=peers, reason="Multiple applications have comparable evidence")
        strongest = [row for row in scored if row[0] == top[0]]
        top = max(strongest, key=lambda row: row[3])
        if sum(row[3] == top[3] for row in strongest) > 1:
            return Association(candidates=peers, reason="Job title does not distinguish the applications")
    if not top[2] or message.category == Kind.UNKNOWN or message.ambiguity:
        return Association(candidates=peers, confidence=0.6, reason="Evidence or sender identity needs confirmation")
    return Association(app=top[1], candidates=peers, confidence=0.99 if top[0] >= 10 else 0.95,
                       reason="Exact identifier and verified sender domain" if top[0] >= 10 else "Verified sender and uniquely supported role or thread", review=False)


def _execution(value: str, level: str = "") -> Lifecycle:
    if value in {State.SUBMISSION_VERIFIED, State.SUBMITTED_UNVERIFIED}:
        return Lifecycle(value)
    if value in {State.CLOSED, State.CANCELLED}:
        return Lifecycle.CLOSED
    if value in {State.SUBMISSION_IN_PROGRESS, State.FORM_IN_PROGRESS}:
        return Lifecycle.APPLICATION_IN_PROGRESS
    if value == State.SUBMISSION_AMBIGUOUS:
        return Lifecycle.SUBMITTED_UNVERIFIED
    if value == State.APPROVAL_REQUIRED:
        return Lifecycle.APPROVAL_REQUIRED
    if value in {State.APPLICATION_PREPARED, State.FORM_COMPLETED}:
        return Lifecycle.MANUAL_HANDOFF if level == "L1" else Lifecycle.PREPARED
    return Lifecycle.ELIGIBILITY_REVIEW if value in {State.INELIGIBLE, State.HUMAN_INPUT_REQUIRED} else Lifecycle.DISCOVERED


class Sentinel:
    def __init__(self, store: Store):
        self.store = store
        with store.connect(write=True) as db:
            for command in SCHEMA:
                db.execute(command)
        self.applicant, self.live = ApplicantLedger(store), LiveLedger(store)

    def targets(self, *, identity: str | None = None) -> list[Target]:
        from .opportunity_sources import Employer, source_matches

        entries = (self.store.private_settings("m7:target:") if identity is None
                   else (self.store.private_setting("m7:target:" + identity),))
        records = {target.id: target for value in entries if value is not None and (target := Target.model_validate(value))}
        if identity is not None and identity in records:
            return [records[identity]]
        employers = [Employer.model_validate(value) for value in self.store.private_settings("m8:employer:")]
        with self.store.connect() as db:
            mail_applications = {}
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mail_attempts'").fetchone():
                mail_applications = {row["app"]: row["admitted"] for row in db.execute(
                    """SELECT o.app,MAX(a.admitted) AS admitted FROM mail_attempts a
                       JOIN mail_outbox o ON o.id=a.outbox WHERE o.kind='email-application'
                       AND (? IS NULL OR o.app=?) GROUP BY o.app""", (identity, identity))}
        applicant = self.applicant
        for row in applicant.rows(app=identity):
            app = row["id"]
            if app in records:
                continue
            data = applicant.review(app)["checklist"]
            if not data.get("posting"):
                continue
            job = Job.model_validate(data["posting"])
            matches = [employer for employer in employers if any(source_matches(source, job.url) for source in employer.sources if source.kind != "careers") or (
                job.employer.casefold() == employer.name.casefold() and urlsplit(job.url).hostname in {urlsplit(employer.website).hostname, urlsplit(employer.careers).hostname})]
            domains = matches[0].recruiting_domains if len(matches) == 1 else ()
            report = applicant.report(app)
            receipt = (report.get("evidence") or {}).get("reference")
            owner_ref = (report.get("owner_evidence") or {}).get("reference")
            identifiers = tuple(filter(None, [job.key.rsplit(":", 1)[-1] if ":" in job.key and not job.key.startswith("https:") else None, receipt, owner_ref]))
            attempted = (report.get("attempt") or {}).get("admitted") or mail_applications.get(app)
            official = _execution(row["state"], row["level"])
            if (owner_ref or app in mail_applications) and official != Lifecycle.SUBMISSION_VERIFIED:
                official = Lifecycle.SUBMITTED_UNVERIFIED
            records[app] = Target(id=app, job=job, identifiers=identifiers, domains=domains,
                                  submitted=datetime.fromisoformat(attempted) if attempted else None, state=official)
        if identity is not None and identity in records:
            return [records[identity]]
        live = self.live
        for row in live.list(app=identity):
            app = row["id"]
            if app in records or not row.get("manifest"):
                continue
            manifest = live.review(app)
            report = live.report(app)
            ref = (report.get("evidence") or {}).get("reference")
            records[app] = Target(id=app, job=manifest.job, state=_execution(row["state"]),
                                  identifiers=tuple(filter(None, (manifest.job.key.rsplit(":", 1)[-1], ref))))
        return list(records.values())

    def target(self, identity: str) -> Target:
        result = next((record for record in self.targets(identity=identity) if record.id == identity), None)
        if not result:
            raise Conflict("Application identity is unavailable for communication review")
        return result

    def register_target(self, target: Target) -> None:
        existing = next((row for row in self.targets(identity=target.id) if row.id == target.id), None)
        if target.state == Lifecycle.SUBMISSION_VERIFIED and (not existing or existing.state != Lifecycle.SUBMISSION_VERIFIED):
            raise Conflict("Owner evidence cannot establish an independently verified submission")
        if existing and target.job.key != existing.job.key:
            raise Conflict("Application identity belongs to a different opportunity")
        self.store.set_private_setting(f"m7:target:{target.id}", target.model_dump(mode="json"))

    def _event(self, db, target: Target, event: Event, reference: str) -> None:
        db.execute("INSERT OR IGNORE INTO recruitment_events(app,origin,event) VALUES(?,?,?)",
                   (target.id, reference, seal(event.model_dump_json().encode())))

    def _current(self, db, target: Target) -> Lifecycle:
        row = db.execute("SELECT event FROM recruitment_events WHERE app=? ORDER BY seq DESC LIMIT 1", (target.id,)).fetchone()
        return Event.model_validate_json(unseal(row[0])).new if row else target.state

    def lifecycle(self, identity: str) -> dict:
        target = self.target(identity)
        with self.store.connect() as db:
            history = [Event.model_validate_json(unseal(row[0])).model_dump(mode="json") for row in db.execute(
                "SELECT event FROM recruitment_events WHERE app=? ORDER BY seq", (identity,))]
            return {"application": identity, "execution_snapshot": target.state, "current": self._current(db, target), "events": history}

    def owner_event(self, identity: str, next_state: Lifecycle, evidence: str) -> None:
        if not evidence.strip() or len(evidence) > 300 or next_state == Lifecycle.SUBMISSION_VERIFIED:
            raise Conflict("Choose a recruitment outcome and a short owner evidence description")
        target = self.target(identity)
        with self.store.connect(write=True) as db:
            self._event(db, target, Event(source="owner", timestamp=utcnow(), evidence=evidence, previous=self._current(db, target), new=next_state,
                                         confidence=1, reviewed=True), "owner:" + str(uuid4()))

    def _save(self, account: str, message: Classification, targets: list[Target]) -> None:
        if message.category == Kind.OTHER and not message.do_not_contact:
            return
        with self.store.connect(write=True) as db:
            if not db.execute("INSERT OR IGNORE INTO mail_messages VALUES(?,?,?,?)", (account, message.message_id, message.thread,
                               seal(message.model_dump_json().encode()))).rowcount:
                return
            prior = db.execute("""SELECT a.app FROM mail_associations a JOIN mail_messages m ON a.account=m.account AND a.message=m.id
                WHERE m.account=? AND m.thread=? AND a.app IS NOT NULL AND a.action IN ('automatic','confirm')
                AND a.seq=(SELECT MAX(p.seq) FROM mail_associations p WHERE p.account=a.account AND p.message=a.message)""", (account, message.thread))
            decision = associate(message, targets, {row[0] for row in prior})
            self._association(db, account, message, decision, "automatic" if decision.app else "review", targets)

    def _association(self, db, account: str, message: Classification, decision: Association, action: str, targets: list[Target]) -> None:
        previous = db.execute("SELECT seq,app FROM mail_associations WHERE account=? AND message=? ORDER BY seq DESC LIMIT 1",
                              (account, message.message_id)).fetchone()
        association = db.execute("INSERT INTO mail_associations(account,message,app,action,evidence) VALUES(?,?,?,?,?)",
                                 (account, message.message_id, decision.app, action, seal(decision.model_dump_json().encode()))).lastrowid
        prior_target = next((target for target in targets if previous and target.id == previous["app"] and target.id != decision.app), None)
        if prior_target:
            current = self._current(db, prior_target)
            # Retain the erroneous transition and record an explicit rollback when it was the latest evidence.
            prior = db.execute("SELECT origin,event FROM recruitment_events WHERE app=? ORDER BY seq DESC LIMIT 1", (prior_target.id,)).fetchone()
            reverted = Event.model_validate_json(unseal(prior["event"])).previous if prior and prior["origin"] == f"mail:{account}:{message.message_id}:{previous['seq']}" else current
            self._event(db, prior_target, Event(source="owner-correction", timestamp=utcnow(), evidence=message.message_id,
                        previous=current, new=reverted, confidence=1, reviewed=True), f"correction:{account}:{message.message_id}:{association}")
        target = next((item for item in targets if item.id == decision.app), None)
        outcome = EVENTS.get(message.category)
        if not target or not outcome:
            return
        old = self._current(db, target)
        last = db.execute("SELECT event FROM recruitment_events WHERE app=? ORDER BY seq DESC LIMIT 1", (target.id,)).fetchone()
        last_event = Event.model_validate_json(unseal(last[0])) if last else None
        stale = last_event and message.received < last_event.timestamp and last_event.source == "gmail"
        lower = PROGRESSION.get(outcome, 0) < PROGRESSION.get(old, 0) and message.category not in {Kind.RESCHEDULED, Kind.CANCELLED}
        if action != "confirm" and (stale or old in FINAL or lower):
            outcome = old
        if message.category in {Kind.INTERVIEW, Kind.RESCHEDULED} and outcome == Lifecycle.INTERVIEW_REQUESTED and any(
            item.kind == "interview" and item.due and not item.uncertainty and re.search(
                r"\b(?:interview (?:is |will be )?(?:on|at|scheduled|confirmed|moved)|interview.{0,25}will take place|rescheduled (?:from|to))\b",
                item.evidence, re.I) for item in message.deadlines):
            outcome = Lifecycle.INTERVIEW_SCHEDULED
        self._event(db, target, Event(source="gmail", timestamp=message.received, evidence=message.message_id, previous=old, new=outcome,
                                     confidence=decision.confidence, reviewed=action == "confirm"), f"mail:{account}:{message.message_id}:{association}")

    def messages(self, account: str) -> list[dict]:
        with self.store.connect() as db:
            rows = db.execute("""SELECT m.classification,a.action,a.evidence FROM mail_messages m LEFT JOIN mail_associations a
                ON a.seq=(SELECT MAX(p.seq) FROM mail_associations p WHERE p.account=m.account AND p.message=m.id)
                WHERE m.account=? ORDER BY m.rowid DESC""", (account,)).fetchall()
        return [{"classification": json.loads(unseal(row["classification"])), "action": row["action"],
                 "association": json.loads(unseal(row["evidence"])) if row["evidence"] else None} for row in rows]

    def review(self, account: str, message: str, action: Literal["confirm", "reject", "unrelated"], app: str | None) -> None:
        targets = self.targets()
        if action == "confirm" and not any(target.id == app for target in targets):
            raise Conflict("Choose a known application to confirm")
        with self.store.connect(write=True) as db:
            row = db.execute("SELECT classification FROM mail_messages WHERE account=? AND id=?", (account, message)).fetchone()
            if not row:
                raise Conflict("Message does not belong to the connected account")
            classification = Classification.model_validate_json(unseal(row[0]))
            if classification.category == Kind.SUSPICIOUS and action == "confirm":
                raise Conflict("Suspicious mail cannot change a recruitment lifecycle")
            decision = Association(app=app if action == "confirm" else None, confidence=1, reason="Owner decision", review=False)
            self._association(db, account, classification, decision, action, targets)

    def sync(self, gmail: Gmail, *, lookback: int = 30, pages: int = 5, provider: ClassifierProvider | None = None) -> dict:
        if not 1 <= lookback <= 180 or not 1 <= pages <= 15:
            raise ValueError("Choose a lookback of 1–180 days and 1–15 pages per sync")
        gmail.require("read")
        account = gmail.connection.account
        key = f"m7:sync:{account}"
        with self.store.worker():
            checkpoint = self.store.private_setting(key) or {}
            if checkpoint.get("retry_after", "") > utcnow().isoformat():
                return {"state": "backoff", "retry_after": checkpoint["retry_after"]}
            targets = self.targets()
            processed, seen, recovered = 0, set(), False
            try:
                live_profile = gmail.profile()
                for _ in range(pages):
                    if not checkpoint.get("start"):
                        checkpoint = {"start": google_id(live_profile.get("historyId")), "phase": "initial", "page": "",
                                      "q": QUERY + " after:" + str(int((utcnow() - timedelta(days=lookback)).timestamp()))}
                        self.store.set_private_setting(key, checkpoint)
                    page = checkpoint.get("page", "")
                    if checkpoint["phase"] == "initial":
                        data = gmail.messages(q=checkpoint["q"], maxResults=100, **({"pageToken": page} if page else {}))
                        items = data.get("messages", [])
                    else:
                        try:
                            data = gmail.history(checkpoint["start"], page)
                        except GmailError as exc:
                            if exc.status != 404 or recovered:
                                raise
                            recovered, checkpoint = True, {}
                            self.store.set_private_setting(key, {})
                            continue
                        items = [new["message"] for row in data.get("history", []) for new in row.get("messagesAdded", [])]
                    if len(items) > 500:
                        raise RemoteUnavailable("Gmail page exceeded the bounded message count")
                    for item in items:
                        identity = google_id(item.get("id"))
                        if identity in seen:
                            continue
                        seen.add(identity)
                        with self.store.connect() as db:
                            stored = db.execute("SELECT 1 FROM mail_messages WHERE account=? AND id=?", (account, identity)).fetchone()
                            related = db.execute("SELECT 1 FROM mail_messages WHERE account=? AND thread=? LIMIT 1", (account, item.get("threadId"))).fetchone()
                        if stored:
                            continue
                        try:
                            meta = gmail.message(identity, format="metadata")
                            if any(label in {"SPAM", "TRASH", "DRAFT", "SENT"} for label in meta.get("labelIds", ())):
                                continue
                            brief = from_gmail(meta)
                            recognized_sender = any(brief.sender.rpartition("@")[2].casefold() in target.domains for target in targets)
                            if checkpoint["phase"] != "initial" and not related and not recognized_sender and not RECRUITMENT.search(brief.subject) and not SUSPICIOUS.search(brief.subject):
                                continue
                            full = from_gmail(gmail.message(identity))
                            if full.id != identity or full.thread != brief.thread:
                                raise RemoteUnavailable("Gmail message identity changed between retrievals")
                        except GmailError as exc:
                            if exc.status == 404:
                                continue
                            raise
                        result = classify(full, provider)
                        self._save(account, result, targets)
                        processed += result.category != Kind.OTHER
                    next_page = data.get("nextPageToken", "")
                    if next_page and (not isinstance(next_page, str) or len(next_page) > 1000 or next_page == page):
                        raise RemoteUnavailable("Gmail returned an invalid continuation token")
                    if next_page:
                        checkpoint["page"] = next_page
                    else:
                        final = checkpoint["start"] if checkpoint["phase"] == "initial" else google_id(data.get("historyId"))
                        checkpoint = {"start": final, "phase": "history", "page": ""}
                    checkpoint.pop("retry_after", None)
                    self.store.set_private_setting(key, checkpoint)
                    if not next_page:
                        break
            except RemoteUnavailable as exc:
                if isinstance(exc, GmailError) and not exc.retryable:
                    raise
                delay = max(30, exc.retry_after if isinstance(exc, GmailError) else 0)
                checkpoint["retry_after"] = (utcnow() + timedelta(seconds=delay)).isoformat()
                self.store.set_private_setting(key, checkpoint)
                return {"state": "retryable", "synced": processed, "retry_after": checkpoint["retry_after"]}
            return {"state": "complete" if not checkpoint.get("page") else "more-pages", "synced": processed, "recovered_history": recovered}

    def upcoming(self, account: str) -> list[dict]:
        rows = self.messages(account)
        latest: dict[tuple, tuple[str, dict]] = {}
        suspended: dict[tuple, str] = {}
        for row in sorted(rows, key=lambda item: item["classification"]["received"], reverse=True):
            message, association = row["classification"], row["association"] or {}
            if row["action"] in {"reject", "unrelated"}:
                continue
            app = association.get("app")
            category = message["category"]
            stamp = message["received"]
            if app and category in {Kind.REJECTION, Kind.WITHDRAWAL}:
                suspended.setdefault((app, "*"), stamp)
            elif app and (category == Kind.CANCELLED or category == Kind.RESCHEDULED and not message["deadlines"]):
                suspended.setdefault((app, "interview"), stamp)
            for item in message["deadlines"]:
                key = (app or message["thread"], item["kind"])
                if app and max(suspended.get((app, "*"), ""), suspended.get(key, "")) >= stamp:
                    continue
                current = latest.get(key)
                if not current or stamp > current[0]:
                    latest[key] = (stamp, {**item, "message": message["message_id"], "application": app, "category": category})
        results = []
        now = utcnow()
        for _, item in latest.values():
            if item["due"]:
                end = datetime.fromisoformat(item["due"].replace("Z", "+00:00"))
            elif item["date_only"]:
                end = datetime.combine(date.fromisoformat(item["date_only"]) + timedelta(days=1), datetime.min.time(), UTC)
            else:
                end = None
            activity = "review" if item["uncertainty"] or not item["application"] or not end else "overdue" if end < now else "upcoming"
            results.append({**item, "status": activity, "priority": "high" if activity != "review" and end and end - now < timedelta(days=2) else "normal"})
        return sorted(results, key=lambda item: (item["due"] or item["date_only"] or "~", item["kind"]))

    def export_ics(self, account: str, target: Path) -> dict:
        lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//HERMES//Local deadlines//EN", "CALSCALE:GREGORIAN"]
        count = 0
        for item in self.upcoming(account):
            if item["status"] == "review":
                continue
            identity = sha256((item["message"] + item["kind"] + item["evidence"]).encode())[:32]
            lines.extend(["BEGIN:VTODO", f"UID:{identity}@hermes.local", "DTSTAMP:" + utcnow().strftime("%Y%m%dT%H%M%SZ"),
                          "SUMMARY:HERMES " + item["kind"] + " action"])
            if item["due"]:
                lines.append("DUE:" + datetime.fromisoformat(item["due"].replace("Z", "+00:00")).astimezone(UTC).strftime("%Y%m%dT%H%M%SZ"))
            else:
                lines.append("DUE;VALUE=DATE:" + item["date_only"].replace("-", ""))
            lines.append("END:VTODO")
            count += 1
        lines.append("END:VCALENDAR")
        path = private_export(target, ApplicantLedger(self.store))
        with path.open("xb") as file:
            file.write(("\r\n".join(lines) + "\r\n").encode())
        return {"exported": str(path), "entries": count}
