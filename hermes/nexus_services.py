"""NEXUS operations over existing owner-scoped HERMES services."""

import base64
import binascii
import re
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, TypeAdapter, model_validator

from . import gmail, knowledge, privacy, screening
from .applicant_browser import NativeOperator
from .applicant_ledger import EXECUTION_BLOCKED
from .applicant_policy import BrowserBlocked, BrowserPermission
from .applicant_workflow import analyze_batch
from .axon import Axon, Review, SourceInput
from .axon_capture import pair, pairing_status, revoke
from .axon_social import read_post
from .candidate import MAX_DOCUMENT
from .hunter import Hunter, Preferences
from .liaison import Contact, Liaison
from .models import Job, Model, Role, utcnow
from .nexus_tasks import RejectedAction, TaskQueue
from .task_diagnostics import mark
from .nexus_views import Views
from .opportunity_sources import Employer
from .provider import ProviderConfig
from .provider_setup import config_for, probe_provider, public_config
from .security import sha256
from .sentinel import Lifecycle, Sentinel
from .store import Conflict, Store


class One(Model):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,150}$")


class Entries(Model):
    ids: tuple[UUID, ...] = Field(min_length=1, max_length=25)


class Company(Model):
    id: str = Field(min_length=1, max_length=160)


class Upload(Model):
    filename: str = Field(pattern=r"^[^/\\:\x00-\x1f]{1,160}$")
    data: str = Field(min_length=1, max_length=((MAX_DOCUMENT + 2) // 3) * 4, repr=False)

    def bytes(self) -> bytes:
        try:
            data = base64.b64decode(self.data, validate=True)
        except binascii.Error as exc:
            raise ValueError("Invalid attachment encoding") from exc
        if not data or len(data) > MAX_DOCUMENT or self.filename in {".", ".."}:
            raise ValueError("Use a named file between 1 byte and 8 MiB")
        return data


class ResumeRegistration(Upload):
    label: str = Field(min_length=1, max_length=150)
    roles: tuple[Role, ...] = Field(min_length=1, max_length=8)
    revision: int = Field(ge=0)


class FactReview(One):
    indexes: list[int] = Field(min_length=1, max_length=100)
    replace: set[int] = Field(default_factory=set)
    revision: int = Field(ge=0)


class BrowserSettings(Model):
    channel: Literal["chrome", "msedge", "chromium"] = "chrome"
    visible: bool = True
    review_seconds: int = Field(default=20, ge=0, le=120)


class Approval(One):
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    operation: Literal["fill", "submit"]


class ExactDraft(One):
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class ReviewedBatch(Model):
    operation: Literal["fill", "submit"]
    entries: tuple[ExactDraft, ...] = Field(min_length=1, max_length=10)


class Send(One):
    grant: UUID


class Stop(Model):
    enabled: bool


class EventReview(One):
    outcome: Lifecycle
    evidence: str = Field(min_length=1, max_length=300)


class TextReview(One):
    evidence: str = Field(min_length=1, max_length=160)
    reference: str = Field(min_length=1, max_length=300)


class DeadlineReview(One):
    date_only: date | None = None
    due: AwareDatetime | None = None
    evidence: str = Field(min_length=1, max_length=300)

    @model_validator(mode="after")
    def reviewed_date(self):
        if (self.date_only is None) == (self.due is None):
            raise ValueError("Provide a calendar date or a date and time with its offset")
        return self


class ScreeningReview(One):
    reuse: screening.Mode
    answer: str | None = Field(default=None, max_length=500)
    facts: list[UUID] = Field(default_factory=list, max_length=30)
    days: int = Field(default=30, ge=1, le=365)


class AssociationReview(One):
    decision: Literal["confirm", "reject", "unrelated"]
    application: str | None = Field(default=None, max_length=150)
    scope: str = Field(pattern=r"^[0-9a-f]{64}$")


class ContactDraft(Model):
    application: UUID
    contact: str = Field(max_length=100)
    category: str = Field(max_length=70)
    subject: str | None = Field(default=None, max_length=220)
    include_resume: bool = False


class SourceOutreach(One):
    recipient: str | None = Field(default=None, max_length=250)
    documents: tuple[Upload, ...] = Field(default=(), max_length=4)


class Watch(One):
    minutes: int = Field(ge=30, le=10080)
    roles: tuple[Role, ...] = ()


class Pairing(Model):
    minutes: int = Field(default=60, ge=5, le=720)


class Retention(Model):
    days: int = Field(ge=1, le=365)


class XPost(Model):
    url: str = Field(min_length=1, max_length=4096)


class MailConnect(Model):
    client: gmail.DesktopClient
    email: str = Field(min_length=3, max_length=254)
    capabilities: list[Literal["read", "draft", "send"]] = Field(min_length=1, max_length=3)


class MailSync(Model):
    lookback: int = Field(default=30, ge=1, le=90)
    pages: int = Field(default=3, ge=1, le=10)


EMPTY = TypeAdapter(dict[Literal[""], None])
ACTIONS = {
    "intake-stage": SourceInput, "intake-commit": TypeAdapter(list[Review]), "x-post": XPost,
    "axon-outreach": SourceOutreach, "opportunity-assistance": One,
    "applications-prepare": Entries, "applications-execute": ReviewedBatch,
    "application-inspect": One, "application-fill": ExactDraft, "application-submit": ExactDraft,
    "application-manual": TextReview, "application-reconcile": One, "application-event": EventReview,
    "candidate-stage": Upload, "candidate-resume": ResumeRegistration, "candidate-facts": FactReview,
    "discovery-register": Employer, "discovery-company": Company, "discovery-alternatives": One, "discovery-prepare": One,
    "discovery-refresh": EMPTY, "provider-probe": EMPTY, "privacy-prune": EMPTY,
    "gmail-connect": MailConnect, "gmail-disconnect": EMPTY, "mail-sync": MailSync, "mail-draft": ContactDraft,
    "mail-publish": ExactDraft, "mail-send": Send, "mail-reconcile": One,
}
IMMEDIATE = {
    "application-approve": Approval, "application-revoke": One, "application-pause": One, "application-resume": One,
    "application-cancel": One, "screening-review": ScreeningReview, "deadline-review": DeadlineReview, "intervention-defer": One,
    "contact-register": Contact, "mail-approve": ExactDraft, "mail-cancel": One, "mail-associate": AssociationReview,
    "discovery-watch": Watch, "discovery-unwatch": One, "preferences": Preferences,
    "provider-config": ProviderConfig, "browser-config": BrowserSettings, "browser-permission": BrowserPermission,
    "browser-revoke": One, "pair": Pairing, "revoke-pairing": EMPTY, "retention": Retention,
    "stop": Stop, "task-cancel": One, "task-retry": One,
}


def _parse(schema, payload):
    return schema.validate_python(payload) if isinstance(schema, TypeAdapter) else schema.model_validate(payload)


def _dump(value):
    if isinstance(value, Model):
        return value.model_dump(mode="json")
    if isinstance(value, list):
        return [_dump(item) for item in value]
    return value


class NexusServices:
    def __init__(self, store: Store, *, axon=None, hunter=None, operator=None, mail_client=None):
        self.store = store
        self.axon = axon or Axon(store)
        self.applicant = self.axon.ledger
        self.hunter = hunter or Hunter(store)
        self.sentinel = Sentinel(store)
        self.liaison = Liaison(store)
        self.operator = operator
        self.mail_client = mail_client or (lambda: gmail.Gmail(store))
        self.tasks = TaskQueue(store, self.run)
        self.views = Views(self)

    def mail_account(self):
        conn = gmail.configured(self.store)
        return conn.account if conn else "offline"

    def draft_account(self, identity):
        with self.store.connect() as db:
            row = db.execute("SELECT account FROM mail_outbox WHERE id=?", (identity,)).fetchone()
        if not row or row[0] not in {self.mail_account(), "offline"}:
            raise Conflict("Draft is unavailable for this Gmail account")
        return row[0]

    def browser_settings(self):
        return BrowserSettings.model_validate(self.store.private_setting("nexus:browser") or {}).model_dump()

    def _operator(self):
        from playwright.sync_api import Error as BrowserError

        if self.operator:
            return self.operator
        settings, config = self.browser_settings(), config_for(self.store)
        def owner_sign_in(page):
            entry = page.url
            try:
                page.wait_for_url(lambda url: url != entry, wait_until="domcontentloaded", timeout=60_000)
                return True
            except BrowserError:
                return False

        return NativeOperator(self.applicant, channel=settings["channel"] if settings["channel"] != "chromium" else None,
                              visible=settings["visible"], hold=settings["review_seconds"] if settings["visible"] else 0,
                              owner=owner_sign_in if settings["visible"] else None,
                              provider=config if config.provider != "offline" and config.allow_remote_labels else None)

    def _browser_action(self, identity, operation, expected_digest=None):
        row = self.applicant.get(identity)
        if not row["permission"] or row["state"] in EXECUTION_BLOCKED or row["reason"] == "owner-paused":
            raise RejectedAction("This application requires an available, current browser permission")
        self.applicant.permission(identity).check(operation)
        if expected_digest is not None and expected_digest != row["digest"]:
            raise RejectedAction("This application changed after the review")
        if operation != "inspect" and not self.applicant.authorization(identity)[operation]:
            raise RejectedAction("Review and authorize this exact browser action")
        return self._operator().work(app=identity, stage=operation, expected_digest=expected_digest)

    def resume_bytes(self, identity):
        current = self.store.profile()
        checklist = self.applicant.review(identity)["checklist"]
        evidence = checklist.get("resume")
        if not evidence or current.revision != checklist.get("profile_revision"):
            raise Conflict("Prepare this application against the current profile before exporting")
        selected = next((item for item in current.resumes if str(item.id) == evidence["id"] and item.sha256 == evidence["sha256"]), None)
        if not selected:
            raise Conflict("No current approved résumé is selected")
        return self.store.asset(selected)

    def calendar(self):
        lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//HERMES//Local deadlines//EN", "CALSCALE:GREGORIAN"]
        for item in self.views.deadlines():
            if item["status"] == "review":
                continue
            proof = item.get("message") or item.get("opportunity") or ""
            key = sha256((proof + item["kind"] + item["evidence"]).encode())[:32]
            lines.extend(["BEGIN:VTODO", f"UID:{key}@hermes.local", "DTSTAMP:" + utcnow().strftime("%Y%m%dT%H%M%SZ"),
                          "SUMMARY:HERMES " + re.sub(r"[^A-Za-z0-9 -]", "", item["kind"]) + " action"])
            lines.append("DUE:" + datetime.fromisoformat(item["due"].replace("Z", "+00:00")).astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
                         if item["due"] else "DUE;VALUE=DATE:" + item["date_only"].replace("-", ""))
            lines.append("END:VTODO")
        return "\r\n".join([*lines, "END:VCALENDAR", ""]).encode()

    def start_action(self, action, payload):
        if schema := ACTIONS.get(action):
            return {"task": self.tasks.submit(action, _dump(_parse(schema, payload)))}
        if schema := IMMEDIATE.get(action):
            return {"result": self.immediate(action, _parse(schema, payload))}
        raise Conflict("Unknown dashboard operation")

    def immediate(self, action, request):
        match action:
            case "application-approve":
                if self.store.stopped():
                    raise Conflict("Emergency stop is active")
                self.applicant.approve(request.id, request.digest, submit=request.operation == "submit")
                return self.applicant.authorization(request.id)
            case "application-revoke":
                self.applicant.revoke_grant(request.id)
            case "application-pause" | "application-resume":
                self.applicant.pause(request.id, action == "application-pause")
            case "application-cancel":
                self.applicant.cancel(request.id)
            case "screening-review":
                return screening.decide(self.store, request.id, request.reuse, request.answer, request.facts, request.days)
            case "deadline-review":
                if request.id not in {item["id"] for item in self.views.deadlines()}:
                    raise Conflict("Choose a current deadline from the recorded source evidence")
                self.store.set_private_setting("nexus:deadline:" + request.id, request.model_dump(mode="json"))
            case "intervention-defer":
                if request.id not in {record.get("id") for record in self.views.interventions()}:
                    raise Conflict("Choose an existing intervention")
                self.store.set_private_setting("nexus:defer:" + request.id, {"id": request.id, "until": (utcnow() + timedelta(hours=24)).isoformat()})
            case "contact-register":
                self.liaison.register(request)
            case "mail-approve":
                if self.store.stopped():
                    raise Conflict("Emergency stop is active")
                return {"grant": self.liaison.approve(self.mail_client(), {request.id: request.digest})}
            case "mail-cancel":
                self.liaison.cancel(request.id, self.draft_account(request.id))
            case "mail-associate":
                mailbox = gmail.configured(self.store)
                if not mailbox or mailbox.review_scope != request.scope:
                    raise Conflict("The reviewed Gmail connection changed. Open the message again.")
                self.sentinel.review(mailbox.account, request.id, request.decision, request.application)
            case "discovery-watch":
                return self.hunter.watch(request.id, request.minutes, request.roles)
            case "discovery-unwatch":
                with self.store.connect(write=True) as db:
                    db.execute("DELETE FROM settings WHERE id=?", ("m8:watch:" + request.id,))
            case "preferences":
                self.store.set_private_setting("m8:preferences", request.model_dump(mode="json"))
            case "provider-config":
                self.store.set_private_setting("owner-provider-configuration", request.model_dump(mode="json"))
                return public_config(request)
            case "browser-config":
                self.store.set_private_setting("nexus:browser", request.model_dump(mode="json"))
            case "browser-permission":
                self.applicant.register(request)
            case "browser-revoke":
                self.applicant.revoke(request.id)
            case "pair":
                return pair(self.store, request.minutes)
            case "revoke-pairing":
                revoke(self.store)
                return pairing_status(self.store)
            case "retention":
                return privacy.retention(self.store, request.days)
            case "stop":
                self.store.stop(request.enabled)
            case "task-cancel":
                return self.tasks.cancel(request.id)
            case "task-retry":
                return self.tasks.retry(request.id)
        return {"ok": True}

    def run(self, action, payload, progress):
        request = _parse(ACTIONS[action], payload)
        progress(30, action.replace("-", " ").capitalize())
        match action:
            case "intake-stage":
                return self.axon.stage(request)
            case "intake-commit":
                return self.axon.commit(request, progress=progress)
            case "x-post":
                return read_post(self.axon, request.url)
            case "opportunity-assistance":
                from .job_intelligence import evaluate, extract
                from .provider import build_provider

                item = self.axon.detail(request.id)
                if (item["reviewed"] or {}).get("application_ledger") != "applicant_jobs":
                    raise Conflict("First review and import this opportunity")
                checklist = self.applicant.review(item["application"])["checklist"]
                if checklist.get("description_origin") != "verified-public-listing":
                    raise Conflict("Configured assistance is limited to verified public requirements")
                job = Job.model_validate(checklist["posting"])
                provider = config_for(self.store)
                analysis = extract(job, build_provider(provider) if provider.provider != "offline" else None)
                return {"analysis": analysis, "fit": evaluate(job, analysis, self.store.profile())}
            case "axon-outreach":
                documents = tuple((document.filename, document.bytes()) for document in request.documents)
                return self.axon.outreach(request.id, address=request.recipient, documents=documents)
            case "applications-prepare":
                results = []
                for index, identity in enumerate(dict.fromkeys(map(str, request.ids))):
                    progress(30 + index * 60 // len(request.ids), f"Preparing application {index + 1} of {len(request.ids)}")
                    results.extend(analyze_batch(self.applicant, [self.applicant.get(identity)], prepare=True))
                return results
            case "application-inspect":
                return self._browser_action(request.id, "inspect")
            case "application-fill" | "application-submit":
                return self._browser_action(request.id, action.removeprefix("application-"), request.digest)
            case "applications-execute":
                if len({entry.id for entry in request.entries}) != len(request.entries):
                    raise RejectedAction("Review each application only once")
                results = []
                for index, item in enumerate(request.entries):
                    progress(30 + index * 60 // len(request.entries), f"Reviewing approved application {index + 1}")
                    if self.store.stopped():
                        results.append({"id": item.id, "reason": "Emergency stop blocked further admission"})
                        break
                    try:
                        results.extend(self._browser_action(item.id, request.operation, item.digest))
                    except (Conflict, BrowserBlocked) as error:
                        results.append({"id": item.id, "reason": str(error)})
                return results
            case "application-manual":
                self.applicant.manual(request.id, request.evidence, request.reference)
                return self.applicant.report(request.id)
            case "application-reconcile":
                mark(operation="application-reconciliation")
                with self.store.worker():
                    self.applicant.recover()
                report = self.applicant.report(request.id)
                if report.get("attempt"):
                    mark(admission="ats-request-admitted", confirmation=report["state"])
                return report
            case "application-event":
                self.sentinel.owner_event(request.id, request.outcome, request.evidence)
                return self.sentinel.lifecycle(request.id)
            case "candidate-stage":
                stage = self.store.stage_bytes(request.filename, request.bytes())
                return knowledge.review(self.store, stage)
            case "candidate-resume":
                owner = self.store.profile()
                if owner.revision != request.revision:
                    raise Conflict("Profile changed. Refresh before attaching an approved résumé.")
                resume = self.store.register_resume(request.label, request.roles, request.bytes())
                return self.store.save_profile(owner.model_copy(update={"resumes": (*owner.resumes, resume)})).model_dump(mode="json")
            case "candidate-facts":
                return knowledge.approve(self.store, request.id, request.indexes, request.replace, request.revision)
            case "discovery-register":
                self.hunter.register(request)
                return {"employer": request.id}
            case "discovery-company":
                return self.hunter.company(request.id)
            case "discovery-alternatives":
                return self.hunter.alternatives(request.id, also_when_open=True)
            case "discovery-prepare":
                return self.hunter.prepare(request.id)
            case "discovery-refresh":
                return self.hunter.refresh_watches()
            case "provider-probe":
                result = probe_provider(config_for(self.store), network=True)
                self.store.set_private_setting("nexus:provider-probe", result)
                return result
            case "privacy-prune":
                return privacy.prune(self.store)
            case "gmail-connect":
                return gmail.connect(self.store, request.client, request.email, request.capabilities)
            case "gmail-disconnect":
                return gmail.disconnect(self.store)
            case "mail-sync":
                return self.sentinel.sync(self.mail_client(), lookback=request.lookback, pages=request.pages)
            case "mail-draft":
                return self.liaison.prepare(str(request.application), request.contact, request.category,
                                            subject=request.subject, include_resume=request.include_resume)
            case "mail-publish":
                return self.liaison.publish_draft(self.mail_client(), request.id, request.digest)
            case "mail-send":
                return self.liaison.send(self.mail_client(), request.id, request.grant.hex)
            case "mail-reconcile":
                return self.liaison.reconcile(self.mail_client(), request.id)
        raise Conflict("Unknown dashboard task")
