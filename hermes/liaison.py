"""Private recruiter contacts, exact communication manifests and durable send admission."""

import base64
import json
import re
from datetime import timedelta
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import format_datetime, getaddresses
from enum import StrEnum
from pathlib import Path
from typing import Literal, cast
from uuid import uuid4

from pydantic import AwareDatetime, Field, model_validator

from .applicant_ledger import foreign_attempt
from .candidate import read_bounded, select_resume
from .career_documents import Kind as DraftKind, generate
from .gmail import Gmail, configured, email_address, google_id
from .ingestion import normalize
from .job_intelligence import evaluate, extract, role_for
from .mail_intelligence import SUSPICIOUS, deadlines
from .models import Model, utcnow
from .resolver import sanitize
from .security import RemoteUnavailable, seal, sha256, unseal
from .sentinel import Event, Lifecycle, Sentinel
from .store import Conflict, Store
from .task_diagnostics import mark


SCHEMA = (
    "CREATE TABLE IF NOT EXISTS mail_outbox(id TEXT PRIMARY KEY,account TEXT,app TEXT,job_key TEXT,kind TEXT,digest TEXT,duplicate TEXT,record BLOB,state TEXT,receipt BLOB)",
    "CREATE INDEX IF NOT EXISTS mail_outbox_app ON mail_outbox(app)",
    "CREATE TABLE IF NOT EXISTS mail_grants(id TEXT PRIMARY KEY,account TEXT,scope TEXT,expires TEXT,remaining INTEGER,revoked INTEGER NOT NULL DEFAULT 0,reviewed BLOB)",
    "CREATE TABLE IF NOT EXISTS mail_attempts(id TEXT PRIMARY KEY,outbox TEXT UNIQUE,duplicate TEXT UNIQUE,account TEXT,admitted TEXT)",
    "CREATE TABLE IF NOT EXISTS mail_opportunity_aliases(outbox TEXT,url_hash TEXT,PRIMARY KEY(outbox,url_hash))",
    "CREATE TABLE IF NOT EXISTS gmail_drafts(outbox TEXT PRIMARY KEY,account TEXT,digest TEXT,state TEXT,receipt BLOB)",
)


class Scope(StrEnum):
    DRAFT_ONLY = "DRAFT_ONLY"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    SUPERVISED_SEND = "SUPERVISED_SEND"
    BATCH_AUTHORIZED_SEND = "BATCH_AUTHORIZED_SEND"


class SendState(StrEnum):
    DRAFT_PREPARED = "DRAFT_PREPARED"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    APPROVED = "APPROVED"
    SEND_ADMITTED = "SEND_ADMITTED"
    SENT_VERIFIED = "SENT_VERIFIED"
    SENT_UNVERIFIED = "SENT_UNVERIFIED"
    SEND_AMBIGUOUS = "SEND_AMBIGUOUS"
    FAILED_RETRYABLE = "FAILED_RETRYABLE"
    FAILED_TERMINAL = "FAILED_TERMINAL"
    CANCELLED = "CANCELLED"


CATEGORIES = {"recruiter", "hiring-manager", "email-application", "research-inquiry", "referral", "follow-up", "assessment-clarification",
              "interview-response", "thank-you", "alternative-role"}
SUBJECTS = {"recruiter": "Interest in", "hiring-manager": "Interest in", "email-application": "Application for", "research-inquiry": "Research inquiry about",
            "referral": "Referral inquiry about", "follow-up": "Follow-up on", "assessment-clarification": "Assessment question for",
            "interview-response": "Interview availability for", "thank-you": "Thank you for considering me for", "alternative-role": "Other opportunities related to"}


class Contact(Model):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")
    name: str = Field(min_length=1, max_length=150)
    title: str = Field(default="", max_length=150)
    employer: str = Field(min_length=1, max_length=150)
    email: str
    profile: str | None = None
    source: str = Field(min_length=1, max_length=500)
    sourced: AwareDatetime = Field(default_factory=utcnow)
    verification: Literal["owner-provided", "public-reviewed"]
    opportunities: tuple[str, ...] = ()
    preferences: str = Field(default="", max_length=300)
    do_not_contact: bool = False

    @model_validator(mode="after")
    def validate_contact(self):
        email_address(self.email)
        if self.sourced > utcnow() or any(ord(char) < 32 for char in self.name + self.employer):
            raise ValueError("Contact metadata is invalid")
        if self.profile and sanitize(self.profile) != self.profile:
            raise ValueError("Use a clean public profile URL")
        if self.verification == "public-reviewed" and sanitize(self.source) != self.source:
            raise ValueError("Public contacts require the exact public source URL")
        return self


class Attachment(Model):
    name: str
    digest: str
    content: str = Field(repr=False)


class Manifest(Model):
    id: str
    account: str
    sender: str
    recipients: tuple[str, ...]
    cc: tuple[str, ...] = ()
    bcc: tuple[str, ...] = ()
    contact_ids: tuple[str, ...]
    category: str
    app: str
    job_key: str
    subject: str
    body_sha256: str
    attachments: tuple[tuple[str, str], ...]
    profile_revision: int
    destination: Literal["gmail.messages.send"] = "gmail.messages.send"
    scope: Scope
    created: AwareDatetime

    def digest(self) -> str:
        return sha256(self.model_dump_json().encode())


class Draft(Model):
    manifest: Manifest
    body: str
    documents: tuple[Attachment, ...]
    provenance: tuple[dict, ...]
    job_revision: str


def _attachment(name: str, content: bytes) -> Attachment:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,115}\.pdf", name, re.I) or len(content) > 6 * 1024 * 1024 or not content.startswith(b"%PDF-"):
        raise ValueError("Only explicitly approved PDF documents with a safe filename are supported")
    from .candidate import extract_document

    extract_document(Path(name), content)
    if re.search(rb"/(?:JavaScript|JS|AA|OpenAction|EmbeddedFile|Launch|RichMedia|XFA)(?=[\s/<>()\[\]])", content):
        raise ValueError("An attachment contains active PDF content")
    return Attachment(name=name, digest=sha256(content), content=base64.b64encode(content).decode())


def _wire(draft: Draft) -> tuple[bytes, str]:
    manifest = draft.manifest
    if sha256(draft.body.encode()) != manifest.body_sha256 or tuple((a.name, a.digest) for a in draft.documents) != manifest.attachments:
        raise Conflict("Draft no longer matches the exact reviewed manifest")
    if any(ord(char) < 32 or ord(char) == 127 for char in manifest.subject):
        raise Conflict("The message subject has an invalid header")
    message = EmailMessage(policy=policy.SMTP)
    message["From"] = email_address(manifest.sender)
    for header, addresses in (("To", manifest.recipients), ("Cc", manifest.cc), ("Bcc", manifest.bcc)):
        if addresses:
            message[header] = ", ".join(email_address(address) for address in addresses)
    identifier = f"hermes.{manifest.id}@{manifest.sender.rpartition('@')[2]}"
    message["Message-ID"] = f"<{identifier}>"
    message["Date"] = format_datetime(manifest.created)
    message["Subject"] = manifest.subject
    message.set_content(draft.body, charset="utf-8")
    for document in draft.documents:
        content = base64.b64decode(document.content, validate=True)
        if sha256(content) != document.digest:
            raise Conflict("Attachment hash differs from the reviewed manifest")
        message.add_attachment(content, maintype="application", subtype="pdf", filename=document.name)
    if draft.documents:
        message.set_boundary(f"hermes-{manifest.id}")
    return message.as_bytes(), identifier


def _signature(raw: bytes) -> tuple:
    message = cast(EmailMessage, BytesParser(policy=policy.default).parsebytes(raw))
    fields = tuple(tuple(sorted(addr.casefold() for _, addr in getaddresses(message.get_all(key, [])))) for key in ("from", "to", "cc", "bcc"))
    body = message.get_body(preferencelist=("plain",))
    parts = tuple((part.get_filename(), sha256(payload)) for part in message.iter_attachments() if isinstance(payload := part.get_payload(decode=True), bytes))
    return (str(message.get("Message-ID")), str(message.get("Subject")), fields,
            body.get_content().replace("\r\n", "\n").rstrip("\n") if body else None, parts)


class Liaison:
    def __init__(self, store: Store):
        self.store, self.sentinel = store, Sentinel(store)
        with store.connect(write=True) as db:
            for command in SCHEMA:
                db.execute(command)

    def contact(self, identity: str) -> Contact:
        row = self.store.private_setting("m7:contact:" + identity)
        if not row:
            raise Conflict("Register and review the exact professional contact first")
        return Contact.model_validate(row)

    def register(self, contact: Contact) -> None:
        with self.store.worker():
            contacts = [Contact.model_validate(value) for value in self.store.private_settings("m7:contact:")]
            existing = next((row for row in contacts if row.id == contact.id), None)
            if existing and existing.email.casefold() != contact.email.casefold():
                raise Conflict("Register a new contact ID when the address changes")
            if any(row.id != contact.id and row.email.casefold() == contact.email.casefold() for row in contacts):
                raise Conflict("This exact mailbox already has a contact record")
            self.store.set_private_setting("m7:contact:" + contact.id, contact.model_dump(mode="json"))

    def suppress(self, address: str) -> None:
        with self.store.worker():
            key = sha256(email_address(address).casefold().encode())
            self.store.set_private_setting("m7:suppress:" + key, {"suppressed": True})

    def _eligible(self, draft: Draft, *, recipient_check: bool = True) -> None:
        manifest = draft.manifest
        profile = self.store.profile()
        target = self.sentinel.target(manifest.app)
        if target.job.key != manifest.job_key or sha256(target.job.model_dump_json().encode()) != draft.job_revision:
            raise Conflict("Opportunity changed. Prepare and review a new communication draft")
        valid_facts = {str(fact.id) for fact in profile.facts if fact.current() and fact.sensitivity != "sensitive"}
        if profile.revision != manifest.profile_revision or any(not set(row.get("fact_ids", ())) <= valid_facts for row in draft.provenance):
            raise Conflict("Candidate evidence changed. Prepare and review a new communication draft")
        if recipient_check:
            addresses = tuple(address.casefold() for address in (*manifest.recipients, *manifest.cc, *manifest.bcc))
            contacts = tuple(self.contact(identity) for identity in manifest.contact_ids)
            if addresses != tuple(item.email.casefold() for item in contacts) or any(item.do_not_contact for item in contacts):
                raise Conflict("Recipient identity or contact permission changed")
            for address in addresses:
                if self.store.private_setting("m7:suppress:" + sha256(address.encode())):
                    raise Conflict("Recipient is suppressed")
            if any(item["classification"].get("do_not_contact") and item["classification"]["sender"].casefold() in addresses
                   for item in self.sentinel.messages(manifest.account)):
                raise Conflict("Recipient requested no further contact")
            if manifest.category == "follow-up" and self.sentinel.lifecycle(manifest.app)["current"] in FINAL_FOLLOWUP:
                raise Conflict("Current recruitment state suppresses follow-up")

    def prepare(self, app: str, contact_id: str, category: str, *, subject: str | None = None, cc: tuple[str, ...] = (), bcc: tuple[str, ...] = (),
                documents: tuple[Path | tuple[str, bytes], ...] = (), include_resume: bool = False, requested_email: str | None = None,
                instruction: str = "", mode: Scope = Scope.REVIEW_REQUIRED, tone: str = "professional", length: str = "short", offline_sender: str | None = None) -> dict:
        if category not in CATEGORIES or tone not in {"professional", "research", "formal", "direct"} or length not in {"short", "standard", "detailed"}:
            raise ValueError("Choose a supported communication category, length and tone")
        if len(cc) + len(bcc) > 4 or len(documents) > 4:
            raise ValueError("Choose at most four additional recipients or documents")
        gmail = configured(self.store)
        account = gmail.account if gmail else "offline"
        sender = gmail.email if gmail else email_address(offline_sender) if offline_sender else "owner@unconnected.example"
        if not gmail:
            mode = Scope.DRAFT_ONLY
        target, contact = self.sentinel.target(app), self.contact(contact_id)
        if category == "email-application" and (not requested_email or email_address(requested_email).casefold() != contact.email.casefold() or not instruction.strip() or SUSPICIOUS.search(instruction)):
            raise Conflict("Email applications require an explicit, reviewed application instruction and its registered exact recipient")
        parties = (contact, *(self.contact(identity) for identity in (*cc, *bcc)))
        if len({item.email.casefold() for item in parties}) != len(parties) or any(item.employer.casefold() != target.job.employer.casefold() for item in parties):
            raise Conflict("All recipients must be distinct reviewed contacts for the exact employer")
        if any(item.opportunities and target.job.key not in item.opportunities and app not in item.opportunities for item in parties):
            raise Conflict("A contact is outside the reviewed opportunity scope")
        owner, analysis = self.store.profile(), extract(target.job)
        if not owner.revision:
            raise Conflict("Review the candidate profile before drafting professional communications")
        fit = evaluate(target.job, analysis, owner)
        kind: DraftKind = "cover-letter" if category == "email-application" else "research-interest" if category == "research-inquiry" else "outreach"
        text = generate(target.job, analysis, owner, fit, kind, tone="direct" if tone == "direct" else "formal", length=length,
                        depth="technical" if tone == "research" else "general")
        intro = {"follow-up": "I would appreciate any update you can share on the application timeline.", "referral": "Would you be open to discussing the referral process?",
                 "assessment-clarification": "Could you clarify the assessment instructions and timing?", "interview-response": "Could you confirm the available interview times?",
                 "thank-you": "Thank you for considering my application.", "alternative-role": "I would welcome guidance on other suitable openings."}.get(category)
        greeting = f"Hello {contact.name}," if tone != "formal" else f"Dear {contact.name},"
        lines = [greeting, *(row.text for row in text.lines)]
        if intro:
            lines.append(intro)
        attachments = []
        if include_resume or category == "email-application":
            role = role_for(target.job)
            resume = select_resume(owner, role) if role else None
            if not resume:
                raise Conflict("Register an approved résumé for this target role")
            attachments.append(_attachment("resume.pdf", self.store.asset(resume)))
        for document in documents:
            name, content = (document.name, read_bounded(document)) if isinstance(document, Path) else document
            attachments.append(_attachment(name, content))
        prescribed = re.search(r"(?:^|\n)\s*(?:required subject|subject(?: line)?)\s*:\s*([^\r\n]+)", instruction, re.I)
        if category == "email-application":
            if prescribed and subject and subject != prescribed[1].strip():
                raise Conflict("The subject differs from the reviewed application instruction")
            requested = {key for key in ("cover letter", "transcript", "writing sample", "research statement") if re.search(r"\b" + key + r"\b", instruction, re.I)}
            associated = {key for key in requested if any(key in re.sub(r"[-_]+", " ", item.name.casefold()) for item in attachments)}
            if requested - associated:
                raise Conflict("Provide the explicitly requested documents as owner-approved PDFs")
        if len({a.name.casefold() for a in attachments}) != len(attachments) or sum(len(a.content) for a in attachments) > 11 * 1024 * 1024:
            raise Conflict("Choose uniquely named attachments within the total size limit")
        if attachments:
            lines.append("Attached: " + ", ".join(item.name for item in attachments) + ".")
        lines.append("Regards")
        body = "\n\n".join(lines)
        title = subject or (prescribed[1].strip() if prescribed else f"{SUBJECTS[category]} {target.job.role or 'the open position'}")
        if not title.strip() or len(title) > 220 or any(ord(char) < 32 or ord(char) == 127 for char in title):
            raise ValueError("Choose a single safe subject line")
        identity = uuid4().hex
        manifest = Manifest(id=identity, account=account, sender=sender, recipients=(contact.email,),
                            cc=tuple(self.contact(identity).email for identity in cc), bcc=tuple(self.contact(identity).email for identity in bcc),
                            contact_ids=(contact_id, *cc, *bcc), category=category, app=app, job_key=target.job.key, subject=title, body_sha256=sha256(body.encode()),
                            attachments=tuple((item.name, item.digest) for item in attachments), profile_revision=owner.revision, scope=mode, created=utcnow())
        provenance = [line.model_dump(mode="json") for line in text.lines]
        if instruction:
            provenance.append({"application_instruction": instruction[:1200], "source": target.job.url})
        draft = Draft(manifest=manifest, body=body, documents=tuple(attachments), provenance=tuple(provenance), job_revision=sha256(target.job.model_dump_json().encode()))
        self._eligible(draft)
        duplicate = sha256(json.dumps([account, target.job.key, category, [p.email.casefold() for p in parties], title,
                                      manifest.body_sha256, manifest.attachments], sort_keys=True).encode())
        with self.store.connect(write=True) as db:
            db.execute("INSERT INTO mail_outbox VALUES(?,?,?,?,?,?,?,?,?,NULL)", (identity, account, app, target.job.key, category, manifest.digest(),
                       duplicate, seal(draft.model_dump_json().encode()), SendState.DRAFT_PREPARED if mode == Scope.DRAFT_ONLY else SendState.APPROVAL_REQUIRED))
        return self.review(identity, account)

    def _row(self, db, identity: str, account: str):
        row = db.execute("SELECT * FROM mail_outbox WHERE id=? AND account=?", (identity, account)).fetchone()
        if not row or not row["record"]:
            raise Conflict("Communication draft is unavailable in this account")
        return row, Draft.model_validate_json(unseal(row["record"]))

    def review(self, identity: str, account: str) -> dict:
        with self.store.connect() as db:
            row, draft = self._row(db, identity, account)
        return {"manifest": draft.manifest.model_dump(mode="json"), "digest": row["digest"], "body": draft.body, "provenance": draft.provenance,
                "state": row["state"], "receipt": json.loads(unseal(row["receipt"])) if row["receipt"] else None}

    def approve(self, gmail: Gmail, reviewed: dict[str, str], *, maximum: int = 1, minutes: int = 20) -> str:
        gmail.require("send")
        if not 1 <= maximum <= len(reviewed) <= 20 or not 1 <= minutes <= 120:
            raise ValueError("Choose exact reviewed messages and a bounded send count and expiry")
        account = gmail.connection.account
        scope = Scope.SUPERVISED_SEND if len(reviewed) == 1 else Scope.BATCH_AUTHORIZED_SEND
        with self.store.worker(), self.store.connect(write=True) as db:
            for identity, digest in reviewed.items():
                row, draft = self._row(db, identity, account)
                if (row["state"] not in {SendState.APPROVAL_REQUIRED, SendState.APPROVED, SendState.FAILED_RETRYABLE} or digest != row["digest"]
                        or draft.manifest.digest() != digest or draft.manifest.scope == Scope.DRAFT_ONLY):
                    raise Conflict("The exact current draft is required for send approval")
                self._eligible(draft)
            identity = uuid4().hex
            db.execute("INSERT INTO mail_grants VALUES(?,?,?,?,?,0,?)", (identity, account, scope, (utcnow() + timedelta(minutes=minutes)).isoformat(),
                       maximum, seal(json.dumps(reviewed).encode())))
            db.executemany("UPDATE mail_outbox SET state=? WHERE id=?", ((SendState.APPROVED, key) for key in reviewed))
        return identity

    def revoke(self, grant: str, account: str) -> None:
        with self.store.connect(write=True) as db:
            if not db.execute("UPDATE mail_grants SET revoked=1 WHERE id=? AND account=?", (grant, account)).rowcount:
                raise Conflict("Communication authorization is unavailable in this account")

    def cancel(self, identity: str, account: str) -> None:
        with self.store.connect(write=True) as db:
            row, _ = self._row(db, identity, account)
            if row["state"] not in {SendState.DRAFT_PREPARED, SendState.APPROVAL_REQUIRED, SendState.APPROVED, SendState.FAILED_RETRYABLE}:
                raise Conflict("Reconcile a previously admitted mail action instead of cancelling it")
            db.execute("UPDATE mail_outbox SET state=? WHERE id=?", (SendState.CANCELLED, identity))

    def publish_draft(self, gmail: Gmail, identity: str, digest: str) -> dict:
        gmail.require("draft")
        account = gmail.connection.account
        with self.store.worker():
            gmail.verify_identity()
            with self.store.connect(write=True) as db:
                row, draft = self._row(db, identity, account)
                if (Store._stopped(db) or row["state"] not in {SendState.DRAFT_PREPARED, SendState.APPROVAL_REQUIRED, SendState.APPROVED}
                        or digest != row["digest"] or draft.manifest.digest() != digest):
                    raise Conflict("Current exact draft review is required for Gmail draft creation")
                self._eligible(draft)
                raw, _ = _wire(draft)
                if not db.execute("INSERT OR IGNORE INTO gmail_drafts VALUES(?,?,?,?,NULL)", (identity, account, digest, "admitted")).rowcount:
                    raise Conflict("Gmail draft creation was already admitted. Check Gmail before any further action")
            reply = gmail.draft(raw)
            receipt = {"gmail_draft_id": google_id(reply.get("id")), "digest": digest}
            with self.store.connect(write=True) as db:
                db.execute("UPDATE gmail_drafts SET state=?,receipt=? WHERE outbox=?", ("created", seal(json.dumps(receipt).encode()), identity))
            return receipt

    def _admit(self, gmail: Gmail, identity: str, grant: str) -> tuple[Draft, bytes]:
        account = gmail.connection.account
        with self.store.connect(write=True) as db:
            row, draft = self._row(db, identity, account)
            permission = db.execute("SELECT * FROM mail_grants WHERE id=? AND account=?", (grant, account)).fetchone()
            if (Store._stopped(db) or row["state"] != SendState.APPROVED or not permission or permission["revoked"] or
                    permission["expires"] <= utcnow().isoformat() or permission["remaining"] < 1 or
                    json.loads(unseal(permission["reviewed"])).get(identity) != row["digest"] or draft.manifest.digest() != row["digest"]):
                raise Conflict("An exact, current communication send authorization is required")
            current = configured(self.store)
            if not current or current.generation != gmail.connection.generation or current.email.casefold() != draft.manifest.sender.casefold():
                raise Conflict("The approved Gmail account is unavailable")
            self._eligible(draft)
            raw, _ = _wire(draft)
            if draft.manifest.category == "email-application":
                target = self.sentinel.target(draft.manifest.app)
                urls = tuple(dict.fromkeys(filter(None, (target.job.url, target.job.apply_url))))
                if target.submitted or target.state in {Lifecycle.SUBMITTED_UNVERIFIED, Lifecycle.SUBMISSION_VERIFIED} or any(
                    foreign_attempt(db, name, target.job.key, urls) for name in ("live_attempts", "browser_attempts", "mail_attempts")):
                    raise Conflict("This opportunity already has an admitted application")
                db.executemany("INSERT OR IGNORE INTO mail_opportunity_aliases VALUES(?,?)",
                               ((identity, sha256(normalize(url)[1].encode())) for url in urls))
            if not db.execute("INSERT OR IGNORE INTO mail_attempts VALUES(?,?,?,?,?)", (uuid4().hex, identity, row["duplicate"], account, utcnow().isoformat())).rowcount:
                raise Conflict("A matching message was already admitted")
            db.execute("UPDATE mail_grants SET remaining=remaining-1 WHERE id=?", (grant,))
            db.execute("UPDATE mail_outbox SET state=? WHERE id=?", (SendState.SEND_ADMITTED, identity))
        return draft, raw

    def _finish(self, identity: str, state: SendState, receipt: dict | None = None) -> None:
        with self.store.connect(write=True) as db:
            db.execute("UPDATE mail_outbox SET state=?,receipt=COALESCE(?,receipt) WHERE id=? AND state IN (?,?,?)",
                       (state, seal(json.dumps(receipt).encode()) if receipt else None, identity, SendState.SEND_ADMITTED, SendState.SEND_AMBIGUOUS, SendState.SENT_UNVERIFIED))
        mark(confirmation=state.value)

    def send(self, gmail: Gmail, identity: str, grant: str, *, fault=None) -> dict:
        gmail.require("send")
        with self.store.worker():
            self.recover()
            gmail.verify_identity()
            if fault:
                fault("before-admission")
            draft, raw = self._admit(gmail, identity, grant)
            mark(admission="mail-request-admitted")
            if fault:
                fault("after-admission")
            try:
                response = gmail.send(raw)
                returned = google_id(response.get("id"))
                if fault:
                    fault("after-request")
            except (Conflict, RemoteUnavailable, ValueError):
                self._finish(identity, SendState.SEND_AMBIGUOUS)
                return self.review(identity, gmail.connection.account)
            self._finish(identity, SendState.SENT_UNVERIFIED, {"gmail_message_id": returned})
            if "read" in gmail.connection.capabilities:
                self._verify(gmail, draft, raw, returned)
            return self.review(identity, gmail.connection.account)

    def recover(self) -> None:
        with self.store.connect(write=True) as db:
            db.execute("UPDATE mail_outbox SET state=? WHERE state=?", (SendState.SEND_AMBIGUOUS, SendState.SEND_ADMITTED))

    def _verify(self, gmail: Gmail, draft: Draft, raw: bytes, message_id: str) -> None:
        manifest = draft.manifest
        try:
            remote = gmail.message(message_id, format="raw")
            encoded = remote.get("raw") or ""
            wire = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
            if remote.get("id") != message_id or "SENT" not in remote.get("labelIds", []) or _signature(wire) != _signature(raw):
                return
        except (RemoteUnavailable, Conflict, ValueError, TypeError):
            return
        self._finish(manifest.id, SendState.SENT_VERIFIED, {"gmail_message_id": message_id, "message_sha256": sha256(wire), "verified": utcnow().isoformat()})
        target = self.sentinel.target(manifest.app)
        with self.store.connect(write=True) as db:
            old = self.sentinel._current(db, target)
            new = Lifecycle.SUBMITTED_UNVERIFIED if manifest.category == "email-application" and old != Lifecycle.SUBMISSION_VERIFIED else Lifecycle.RECRUITER_CONTACTED
            self.sentinel._event(db, target, Event(source="gmail-sent-copy", timestamp=utcnow(), evidence=message_id, previous=old,
                                 new=old if old in FINAL_FOLLOWUP else new, confidence=1, reviewed=True), "sent:" + manifest.id)

    def reconcile(self, gmail: Gmail, identity: str) -> dict:
        mark(operation="mail-reconciliation")
        gmail.require("read")
        with self.store.worker():
            self.recover()
            account = gmail.connection.account
            with self.store.connect() as db:
                row, draft = self._row(db, identity, account)
            mark(confirmation=row["state"])
            if row["state"] not in {SendState.SEND_AMBIGUOUS, SendState.SENT_UNVERIFIED}:
                return self.review(identity, account)
            raw, message_id = _wire(draft)
            receipt = json.loads(unseal(row["receipt"])) if row["receipt"] else {}
            known = receipt.get("gmail_message_id")
            if not known:
                listed = gmail.messages(q=f"in:sent rfc822msgid:{message_id}", maxResults=3)
                matches = listed.get("messages", [])
                if len(matches) == 1 and not listed.get("nextPageToken"):
                    known = google_id(matches[0].get("id"))
            if known:
                self._verify(gmail, draft, raw, known)
            return self.review(identity, account)

    def followups(self, minimum: int = 10) -> list[dict]:
        if not 3 <= minimum <= 90:
            raise ValueError("Follow-up interval must be 3–90 days")
        connection = configured(self.store)
        account = connection.account if connection else ""
        inbox = self.sentinel.messages(account)
        contacts = [Contact.model_validate(item) for item in self.store.private_settings("m7:contact:")]
        cutoff = utcnow() - timedelta(days=minimum)
        results = []
        for target in self.sentinel.targets():
            current = self.sentinel.lifecycle(target.id)["current"]
            if not target.submitted or target.submitted > cutoff or current in FINAL_FOLLOWUP:
                continue
            schedule = deadlines(target.job.description, target.submitted)
            if any(not item.uncertainty and item.kind in {"application", "follow-up"}
                   and (item.due and item.due > utcnow() or item.date_only and item.date_only >= utcnow().date()) for item in schedule):
                continue
            if any((item["association"] or {}).get("app") == target.id or target.id in (item["association"] or {}).get("candidates", []) for item in inbox):
                continue
            with self.store.connect() as db:
                recent = db.execute("SELECT 1 FROM mail_outbox o JOIN mail_attempts a ON a.outbox=o.id WHERE o.app=? AND a.admitted>?", (target.id, cutoff.isoformat())).fetchone()
            if recent:
                continue
            for contact in contacts:
                if contact.do_not_contact or contact.employer.casefold() != target.job.employer.casefold() or (contact.opportunities and not {target.id, target.job.key}.intersection(contact.opportunities)):
                    continue
                if any(item["classification"].get("do_not_contact") and item["classification"]["sender"].casefold() == contact.email.casefold() for item in inbox):
                    continue
                if not self.store.private_setting("m7:suppress:" + sha256(contact.email.casefold().encode())):
                    results.append({"application": target.id, "contact": contact.id, "recommended": "review-only follow-up", "days_since_submission": (utcnow() - target.submitted).days})
        return results


FINAL_FOLLOWUP = {Lifecycle.REJECTED, Lifecycle.WITHDRAWN, Lifecycle.CLOSED, Lifecycle.RECRUITER_REPLIED, Lifecycle.ASSESSMENT_PENDING,
                  Lifecycle.ASSESSMENT_COMPLETED, Lifecycle.INTERVIEW_REQUESTED, Lifecycle.INTERVIEW_SCHEDULED, Lifecycle.INTERVIEW_COMPLETED,
                  Lifecycle.OFFER_RECEIVED, Lifecycle.OFFER_ACCEPTED, Lifecycle.OFFER_DECLINED}
