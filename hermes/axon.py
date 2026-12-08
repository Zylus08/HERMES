"""Staged source evidence and reviewed opportunity routing."""

from __future__ import annotations

import base64
import binascii
import json
import re
from collections.abc import Callable
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from pydantic import AwareDatetime, ConfigDict, Field, model_validator

from . import axon_inputs
from .adapters import ADAPTERS
from .applicant_ledger import ApplicantLedger
from .applicant_policy import BrowserBlocked, Level
from .applicant_workflow import _artifact, capability
from .axon_extract import Kind, Proposal, Route, application_recipients, extract_opportunities, social_kind
from .job_intelligence import Outcome
from .models import Availability, Job, Model, State, utcnow
from .portal_catalog import recognize
from .resolver import HTTPResult, Resolution, official, request_public, resolve, sanitize
from .security import MOCK_HOST, RemoteUnavailable, UnsafeURL, seal, sha256, unseal
from .store import Conflict, ReadProjection, Store

MAX_UPLOAD = 8 * 1024 * 1024
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS axon_sources (
        id TEXT PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL, created TEXT NOT NULL,
        meta BLOB NOT NULL, original BLOB NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS axon_opportunities (
        id TEXT PRIMARY KEY, source TEXT NOT NULL REFERENCES axon_sources(id), route TEXT NOT NULL,
        source_position INTEGER NOT NULL, plan BLOB NOT NULL, review BLOB, batch TEXT, application TEXT)""",
    "CREATE INDEX IF NOT EXISTS axon_lookup ON axon_opportunities(route, source, source_position)",
)
TERMINAL = {Route.CLOSED, Route.INELIGIBLE, Route.SUSPICIOUS, Route.UNSUPPORTED}


class SourceInput(Model):
    model_config = ConfigDict(str_strip_whitespace=False)
    kind: Kind = Kind.TEXT
    text: str = Field(default="", max_length=axon_inputs.MAX_TEXT, repr=False)
    source_url: str | None = Field(default=None, max_length=4096)
    links: tuple[str, ...] = Field(default=(), max_length=40)
    filename: str | None = Field(default=None, max_length=180)
    data: str | None = Field(default=None, max_length=((MAX_UPLOAD + 2) // 3) * 4, repr=False)

    @model_validator(mode="after")
    def check(self):
        if (self.filename is None) != (self.data is None):
            raise ValueError("Supply both a filename and file content")
        if self.filename and (re.search(r"[/\\:\x00-\x1f]", self.filename) or self.filename in {".", ".."}):
            raise ValueError("Use a plain filename")
        if self.data is not None and self.kind not in {Kind.SCREENSHOT, Kind.DOCUMENT}:
            raise ValueError("Choose screenshot or document for file inputs")
        if not any((self.text, self.source_url, self.links, self.data)):
            raise ValueError("Provide opportunity text, links, or a document")
        if any(len(link) > 4096 for link in self.links):
            raise ValueError("Selected links must fit the URL size limit")
        return self


class OpportunitySource(Model):
    model_config = ConfigDict(str_strip_whitespace=False)
    id: UUID
    kind: Kind
    original_sha256: str
    original_ref: str
    captured_at: AwareDatetime
    provenance: str
    filename: str | None = None
    source_url: str | None = None
    text: str = Field(repr=False)
    regions: list[dict] = Field(default_factory=list)
    synthetic: bool = False


class Review(Model):
    id: UUID
    employer: str | None = Field(default=None, min_length=1, max_length=150)
    role: str | None = Field(default=None, min_length=1, max_length=160)
    link: str | None = Field(default=None, max_length=4096)
    route: Literal[Route.DIRECT, Route.HANDOFF, Route.REVIEW] | None = None


def protected_resolution(url: str, fetch: Callable[[str], HTTPResult] | None = None) -> Resolution:
    def permitted(destination: str) -> HTTPResult:
        if social_kind(destination):
            raise UnsafeURL("Open social posts in your browser and capture their visible content")
        return (fetch or (lambda public: request_public("GET", public)))(destination)

    return resolve(url, permitted, visible_only=True)


def _encode(value: object) -> bytes:
    return seal(json.dumps(value, ensure_ascii=False, default=str).encode())


def _decode(value: bytes) -> dict:
    return json.loads(unseal(value))


class Axon:
    def __init__(self, store: Store, *, resolver=protected_resolution, lookup=None):
        self.store = store
        self.ledger = ApplicantLedger(store)
        self.search_projection = ReadProjection()
        self.source_projection = ReadProjection()
        self.resolver = resolver
        self.lookup = lookup or (lambda platform, url: ADAPTERS[platform].lookup(url))
        with store.connect(write=True) as db:
            for statement in SCHEMA:
                db.execute(statement)

    def stage(self, item: SourceInput, *, origin: str | None = None) -> dict:
        captured = utcnow()
        identity = uuid4()
        source_url = sanitize(item.source_url) if item.source_url else None
        links = tuple(dict.fromkeys(sanitize(link) for link in item.links))
        if item.data is not None:
            try:
                original = base64.b64decode(item.data, validate=True)
            except binascii.Error as exc:
                raise ValueError("Attachment encoding is invalid") from exc
            parts, provenance, regions = axon_inputs.document(item.filename, original, item.text)
        else:
            original = item.model_dump_json().encode()
            provenance, regions = origin or ("browser-owner-selection" if item.kind == Kind.CAPTURE else "owner-supplied"), []
            parts = [item.text or (source_url if not links else "") or ""]
        if links:
            visible = [link for link in links if link not in parts[-1]]
            if visible:
                parts[-1] += "\n" + "\n".join(f"Apply: {link}" for link in visible) if parts[-1].strip() else "\n".join(visible)
        combined = "\n\n".join(parts)
        if len(combined) > axon_inputs.MAX_TEXT:
            raise ValueError("Extracted evidence exceeds the text limit")
        original_sha = sha256(original)
        dedup = sha256(json.dumps([item.kind, source_url, original_sha, sha256(combined.encode()), provenance]).encode())
        source = OpportunitySource(id=identity, kind=item.kind, original_sha256=original_sha, captured_at=captured,
                                   original_ref=f"axon:{identity}", source_url=source_url, filename=item.filename,
                                   text=combined, provenance=provenance, regions=regions)
        offset, proposals = 0, []
        for part in parts:
            proposals.extend(proposal.model_copy(update={
                "evidence": tuple(e.model_copy(update={"start": e.start + offset, "end": e.end + offset})
                                  for e in proposal.evidence),
                "section": tuple(position + offset for position in proposal.section) if proposal.section else None,
                "source_links": tuple(link.model_copy(update={"start": link.start + offset, "end": link.end + offset})
                                      for link in proposal.source_links),
            }) for proposal in extract_opportunities(part, captured, source_url, links))
            offset += len(part) + 2
        if len(proposals) > 250:
            raise ValueError("Split imports into batches of at most 250 opportunities")
        with self.store.connect(write=True) as db:
            old = db.execute("SELECT id FROM axon_sources WHERE fingerprint=?", (dedup,)).fetchone()
            if old:
                identity = UUID(old[0])
            else:
                db.execute("INSERT INTO axon_sources VALUES(?,?,?,?,?)",
                           (str(identity), dedup, captured.isoformat(), seal(source.model_dump_json().encode()), seal(original)))
                db.executemany("INSERT INTO axon_opportunities(id,source,route,source_position,plan) VALUES(?,?,?,?,?)", (
                    (proposal.id, str(identity), proposal.route, index, seal(proposal.model_dump_json().encode()))
                    for index, proposal in enumerate(proposals)
                ))
        return self.source(str(identity))

    def source(self, identity: str) -> dict:
        with self.store.connect() as db:
            source = db.execute("SELECT meta FROM axon_sources WHERE id=?", (identity,)).fetchone()
            if not source:
                raise Conflict("Opportunity source does not exist")
            rows = db.execute("SELECT * FROM axon_opportunities WHERE source=? ORDER BY source_position", (identity,)).fetchall()
        return {"source": _decode(source["meta"]), "opportunities": [self._detail(row) for row in rows]}

    def original(self, identity: str) -> tuple[dict, bytes]:
        with self.store.connect() as db:
            source = db.execute("SELECT meta,original FROM axon_sources WHERE id=?", (identity,)).fetchone()
        if not source:
            raise Conflict("Opportunity source does not exist")
        return _decode(source["meta"]), unseal(source["original"])

    @staticmethod
    def _detail(row) -> dict:
        return {"proposal": _decode(row["plan"]), "source": row["source"], "batch": row["batch"],
                "application": row["application"], "reviewed": _decode(row["review"]) if row["review"] else None}

    def detail(self, identity: str) -> dict:
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM axon_opportunities WHERE id=?", (identity,)).fetchone()
        if not row:
            raise Conflict("Opportunity does not exist")
        return self._detail(row)

    @staticmethod
    def _search_card(plan, review):
        proposal = _decode(plan)
        reviewed = _decode(review) if review else {}
        title = {**proposal, **reviewed}
        fit = reviewed.get("fit", {})
        return {
            "fingerprint": " ".join(str(title.get(field, "")) for field in ("employer", "role", "route", "links")).casefold(),
            "employer": title["employer"], "role": title["role"], "route": title["route"],
            "employment": " ".join(e["value"] for e in proposal["evidence"] if e["field"] == "employment"),
            "location": " ".join(e["value"] for e in proposal["evidence"] if e["field"] == "location"),
            "availability": reviewed.get("availability"),
            "eligibility": fit.get("eligibility"), "compatibility": fit.get("compatibility"),
            "profile_revision": reviewed.get("profile_revision"), "fact_ids": tuple(fit.get("supporting_facts", ())),
            "proposal_role": proposal["role"], "review_reasons": tuple(proposal["review"]),
            "deadlines": tuple(proposal["deadlines"]),
            "deadline": min((entry["due"] or entry["date_only"] for entry in proposal["deadlines"]
                             if entry["due"] or entry["date_only"]), default=""),
        }

    def _source_kind(self, row):
        return self.source_projection.get(row["source"], (row["meta"],), lambda meta: _decode(meta)["kind"])

    def summaries(self):
        """Return current protected cards for ledger-wide counts and inboxes."""
        with self.store.connect() as db:
            rows = db.execute("""SELECT o.id,o.source,o.application,o.plan,o.review,s.meta
                FROM axon_opportunities o JOIN axon_sources s ON s.id=o.source
                ORDER BY s.created DESC,o.source_position""").fetchall()
        return [
            {**self.search_projection.get(row["id"], (row["plan"], row["review"]), self._search_card),
             "id": row["id"], "application": row["application"], "source": row["source"],
             "kind": self._source_kind(row), "reviewed": row["review"] is not None}
            for row in rows
        ]

    def list(self, *, route: Route | None = None, query: str = "", offset: int = 0, limit: int = 50,
             filters: dict | None = None, sort: str = "latest", awaiting: bool = False) -> dict:
        filters = filters or {}
        try:
            minimum = float(filters.get("minimum", 0))
        except ValueError as exc:
            raise ValueError("Enter a numeric minimum compatibility score") from exc
        if "minimum" in filters and not 0 <= minimum <= 100:
            raise ValueError("Minimum compatibility must be between 0 and 100")
        profile = self.store.profile()
        current_facts = {str(item.id) for item in profile.facts if item.current()}
        needle = query.casefold().strip()
        with self.store.connect() as db:
            rows = db.execute("""SELECT o.*,s.meta,s.created,j.level,j.state FROM axon_opportunities o JOIN axon_sources s ON s.id=o.source
                LEFT JOIN applicant_jobs j ON j.id=o.application WHERE (? IS NULL OR o.route=?)
                AND (NOT ? OR o.review IS NULL) ORDER BY s.created DESC,o.source_position""", (route, route, awaiting))
            items = []
            for row in rows:
                card = self.search_projection.get(row["id"], (row["plan"], row["review"]), self._search_card)
                if needle and needle not in card["fingerprint"]:
                    continue
                current = card["profile_revision"] == profile.revision and current_facts.issuperset(card["fact_ids"])
                values = {key: card[key] for key in ("employer", "role", "employment", "location", "deadline")}
                values.update(source=self._source_kind(row), availability=card["availability"] or row["state"] or card["route"],
                              eligibility=card["eligibility"] if current else None, capability=row["level"],
                              imported=row["created"], review="reviewed" if row["review"] else "pending")
                if any(value.casefold() not in str(values.get(field) or "").casefold()
                       for field, value in filters.items() if field != "minimum"):
                    continue
                score = card["compatibility"] if current else None
                if "minimum" in filters and (score is None or score < minimum):
                    continue
                items.append((row, values, score, current))
        if sort == "oldest":
            items.sort(key=lambda item: item[1]["imported"])
        elif sort in {"employer", "deadline"}:
            items.sort(key=lambda item: (item[1][sort] or "~").casefold())
        elif sort == "compatibility":
            items.sort(key=lambda item: -(item[2] if item[2] is not None else -1))
        page = []
        for row, values, score, current in items[offset:offset + limit]:
            item = self._detail(row)
            for field in ("summary", "evidence"):
                item["proposal"].pop(field, None)
            if not current and item["reviewed"]:
                item["reviewed"].pop("fit", None)
            page.append({**item, "metadata": values, "compatibility": score})
        return {"total": len(items), "items": page}

    def _review(self, item: dict, review: Review) -> tuple[Proposal, str | None]:
        proposal = Proposal.model_validate(item["proposal"])
        eligible = set(proposal.links) | {e.value for e in proposal.evidence if e.field == "unclassified_url"}
        link = sanitize(review.link) if review.link else (proposal.links[0] if len(proposal.links) == 1 else None)
        if link and (link not in eligible or social_kind(link)):
            raise Conflict("The reviewed link must appear in the role's source evidence")
        route = review.route or proposal.route
        if proposal.route in TERMINAL:
            if review.route is not None or review.link is not None:
                raise Conflict("Review blocked sources independently before creating a new intake")
            link = None
        if route == Route.DIRECT and not link:
            raise Conflict("Select the exact application destination")
        if review.link and review.route is None and proposal.route == Route.REVIEW:
            route = Route.DIRECT
        if link and not review.link and proposal.association not in {"single", "posting"}:
            route, link = Route.REVIEW, None
        if link and review.link and not (review.role or proposal.role) and proposal.association != "posting":
            raise Conflict("Confirm the intended role and exact application destination")
        return proposal.model_copy(update={"route": route, "employer": review.employer or proposal.employer,
                                           "role": review.role or proposal.role}), link if route == Route.DIRECT else None

    def _existing(self, key: str, url: str) -> dict | None:
        with self.store.connect() as db:
            for table, column in (("applicant_jobs", "canonical"), ("applications", "fingerprint"), ("live_applications", "fingerprint")):
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                    row = db.execute(f"SELECT id,batch,state FROM {table} WHERE {column}=? OR (url=? AND url<>'') LIMIT 1",
                                     (key, url)).fetchone()
                    if row:
                        return {"result": "duplicate", **dict(row), "ledger": table}
        return None

    def _prepare(self, proposal: Proposal, link: str | None, batch: str) -> tuple[dict, dict | None]:
        route = proposal.route
        if route in TERMINAL | {Route.DISCOVERY, Route.HANDOFF, Route.REVIEW}:
            return {"route": route, "employer": proposal.employer, "role": proposal.role, "link": link}, None
        employer, role = proposal.employer, proposal.role
        owner = self.store.profile()
        target, handoff = link or "", link or proposal.source_url or ""
        key = target or "axon:" + sha256(f"{employer.casefold()}\n{role.casefold()}\n{proposal.contacts or proposal.source_url or proposal.id}".encode())
        job = None
        reason = ""
        availability = Availability.UNKNOWN
        verified_link = False
        public_posting = None
        link_resolution = None
        if link:
            try:
                match = official(link)
                portal_key = recognize(link).identity
                key = match[1] if match else portal_key or link
                if previous := self._existing(key, target):
                    return {"route": route, "employer": employer, "role": role, "link": target}, previous
                if urlsplit(link).hostname == MOCK_HOST:
                    raise UnsafeURL("Use the isolated fixture workflow for synthetic URLs")
                registered = next((permission for permission in self.ledger.permissions()
                                   if link in {permission.posting_url, permission.entry_url}), None)
                if registered:
                    key, target, handoff = registered.key, registered.posting_url, registered.entry_url
                    employer, role = employer or registered.employer, role or registered.role.value
                    verified_link = True
                else:
                    result = self.resolver(link)
                    link_resolution = result.model_dump(mode="json", exclude={"posting"})
                    key, target = result.canonical_key, result.official_url or result.url
                    if social_kind(target):
                        raise UnsafeURL("Social content requires an explicit owner capture")
                    handoff = target
                    reason = result.reason
                    public_posting = result.posting
                    if result.platform and result.official_url:
                        job = self.lookup(result.platform, target)
                        if job.key != key:
                            raise UnsafeURL("The posting requisition differs from the reviewed destination")
                        verified_link = True
                    elif result.state == "EXPIRED":
                        availability, route = Availability.CLOSED, Route.CLOSED
                    elif result.state == "AUTHENTICATION_REQUIRED":
                        route = Route.HANDOFF
                    elif result.state in {"RETRYABLE", "INACCESSIBLE", "ACCESS_BLOCKED"}:
                        reason = result.reason
                    elif result.state == "UNSUPPORTED":
                        route = Route.HANDOFF
                    else:
                        verified_link = result.state == "RESOLVED"
                        if public_posting:
                            availability = Availability.ACTIVE
            except UnsafeURL:
                return {"route": Route.SUSPICIOUS, "employer": employer, "role": role,
                        "reason": "Link destination failed validation"}, None
            except (RemoteUnavailable, BrowserBlocked, ValueError):
                reason = "Public listing verification unavailable; review manually"
        if job is None:
            if public_posting:
                from .applicant_packet import public_text

                employer = public_posting.get("employer") or employer
                role = public_posting.get("role") or role
                description = public_text(public_posting.get("description") or "") or proposal.summary
            else:
                description = proposal.summary
            job = Job(platform="tenant-static", key=key, url=target, employer=employer or (urlsplit(target).hostname or "Employer awaiting review"),
                      role=role or "Role awaiting review", description=description,
                      availability=availability, apply_url=handoff if link else None)
        elif job.apply_url:
            handoff = job.apply_url
        if previous := self._existing(job.key, target):
            return {"route": route, "employer": job.employer, "role": job.role, "link": target}, previous
        permission = next((item for item in self.ledger.permissions() if item.key == job.key), None) if verified_link else None
        public_description = job.platform != "tenant-static" or bool(public_posting and public_posting.get("description"))
        checklist = _artifact(owner, job, permission.role if permission else None, handoff,
                              description_origin="verified-public-listing" if public_description else "owner-supplied")
        association = None
        if link:
            association = sha256(json.dumps([proposal.id, sha256(proposal.summary.encode()), proposal.employer, proposal.role,
                                            link, target, job.key, job.employer, job.role], ensure_ascii=False).encode())
            checklist["axon_association"] = association
        level, capability_reason = capability(permission, owner.revision)
        state = State.APPLICATION_PREPARED if owner.revision else State.JOB_EXTRACTED
        if job.availability == Availability.CLOSED:
            level, state, route = Level.L0, State.CLOSED, Route.CLOSED
            permission = None
        elif checklist["intelligence"]["eligibility"] == Outcome.NOT_SATISFIED:
            level, state, route = Level.L0, State.INELIGIBLE, Route.INELIGIBLE
            permission = None
        elif job.availability == Availability.AUTHENTICATION:
            state, route = State.AUTHENTICATION_REQUIRED, Route.HANDOFF
        elif job.availability == Availability.TEMPORARY:
            state = State.FAILED_RETRYABLE
        review = {"route": route, "employer": job.employer, "role": job.role, "link": target or None,
                  "reason": reason or capability_reason, "fit": checklist["intelligence"], "handoff": handoff or None,
                  "availability": job.availability, "link_resolution": link_resolution, "association": association,
                  "profile_revision": owner.revision}
        return review, self.ledger.add(batch, job.key, job.url, permission, level, state, reason or capability_reason, checklist)

    def commit_one(self, review: Review, batch: str) -> dict:
        identity = str(review.id)
        item = self.detail(identity)
        if item["reviewed"]:
            return item
        proposal, link = self._review(item, review)
        result, application = self._prepare(proposal, link, batch)
        ledger = (application or {}).get("ledger")
        result["application_ledger"] = ledger or ("applicant_jobs" if application else None)
        result["result"] = (application or {}).get("result", "reviewed")
        with self.store.connect(write=True) as db:
            db.execute("""UPDATE axon_opportunities SET route=?,review=?,batch=?,application=?
                WHERE id=? AND review IS NULL""", (result["route"], _encode(result), batch,
                                                    (application or {}).get("id"), identity))
        return self.detail(identity)

    def commit(self, reviews: list[Review], *, progress=None) -> dict:
        if not 1 <= len(reviews) <= 50 or len({item.id for item in reviews}) != len(reviews):
            raise ValueError("Review between 1 and 50 distinct opportunities per batch")
        for review in reviews:
            item = self.detail(str(review.id))
            if not item["reviewed"]:
                self._review(item, review)
        with self.store.worker():
            batch = str(uuid4())
            items = []
            for index, review in enumerate(reviews):
                if progress:
                    progress(30 + index * 60 // len(reviews), f"Reviewing destination {index + 1} of {len(reviews)}")
                items.append(self.commit_one(review, batch))
            return {"batch": batch, "items": items}

    def outreach(self, identity: str, *, address: str | None = None, documents=()) -> dict:
        from .career_documents import generate
        from .gmail import email_address
        from .job_intelligence import evaluate, extract
        from .liaison import Contact, Liaison

        item = self.detail(identity)
        reviewed = item["reviewed"] or {}
        app = item["application"]
        if not app or reviewed.get("application_ledger") != "applicant_jobs":
            raise Conflict("Review this opportunity before preparing outreach")
        proposal = Proposal.model_validate(item["proposal"])
        route = reviewed["route"]
        if route not in {Route.EMAIL, Route.OUTREACH, Route.REFERRAL}:
            raise Conflict("This opportunity does not have an approved outreach route")
        owner = self.store.profile()
        if not owner.revision:
            raise Conflict("Review the candidate profile before generating outreach")
        job = Job.model_validate(self.ledger.review(app)["checklist"]["posting"])
        recruiter = next((e.value for e in proposal.evidence if e.field == "recruiter"), "")
        if address is None:
            if route == Route.EMAIL:
                raise Conflict("Select and verify the exact published recipient")
            if not proposal.source_url:
                raise Conflict("Confirm the external profile or contact before sending a message")
            analysis = extract(job)
            draft = generate(job, analysis, owner, evaluate(job, analysis, owner), kind="outreach", length="short")
            question = ("Would you be open to discussing the referral process?" if route == Route.REFERRAL
                        else "Could you share the next step for applying?")
            return {"mode": "platform-handoff", "url": proposal.source_url,
                    "text": "\n\n".join([f"Hello {recruiter}," if recruiter else "Hello,",
                                         *(line.text for line in draft.lines), question, "Regards"])}
        address = email_address(address).casefold()
        if address not in proposal.contacts:
            raise Conflict("Use an exact contact stated in the original evidence")
        if route == Route.EMAIL and address not in application_recipients(proposal.summary):
            raise Conflict("The application instructions do not identify this exact recipient")
        category = {Route.EMAIL: "email-application", Route.OUTREACH: "recruiter", Route.REFERRAL: "referral"}[route]
        liaison = Liaison(self.store)
        contact_id = "axon-" + sha256((app + address).encode())[:32]
        liaison.register(Contact(id=contact_id, name=recruiter or "Hiring team", employer=job.employer, email=address,
                                 source=f"axon:{item['source']}", verification="owner-provided", opportunities=(app,)))
        return liaison.prepare(app, contact_id, category, requested_email=address if route == Route.EMAIL else None,
                               instruction=proposal.summary if route == Route.EMAIL else "", documents=documents)
