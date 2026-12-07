"""Employer-scoped discovery, freshness, ranking and applicant fallback."""

import json
import re
from datetime import datetime, timedelta
from urllib.parse import urlsplit
from uuid import uuid4

from pydantic import Field

from .applicant_ledger import ApplicantLedger, FINAL, foreign_attempt
from .applicant_policy import BrowserPermission, Level
from .applicant_workflow import _artifact, analyze_batch, capability
from .gmail import email_address
from .ingestion import posting_path
from .job_intelligence import Outcome, evaluate, extract, role_for
from .models import Availability, Job, Model, Role, State, utcnow
from .opportunity_sources import Employer, Fetch, Opportunity, Source, fetch_public, list_openings, source_matches
from .portal_catalog import recognize
from .resolver import official
from .security import seal, sha256, unseal
from .store import Conflict, Store


MIN_INTERVAL = timedelta(minutes=15)
MAX_FRESH = timedelta(hours=24)
JOB_CONTACT = re.compile(r"\b(?:apply by email to|email (?:your|the) (?:application|résumé|resume) to|send (?:your|the) (?:application|résumé|resume) to)\s+"
                         r"([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,24})\b", re.I)


class Preferences(Model):
    roles: tuple[Role, ...] = ()
    role_priority: dict[Role, int] = Field(default_factory=dict)
    excluded_roles: tuple[Role, ...] = ()
    excluded_employers: tuple[str, ...] = ()
    preferred_employers: tuple[str, ...] = ()
    locations: tuple[str, ...] = ()
    employment: tuple[str, ...] = ()
    remote: tuple[str, ...] = ()
    internship_months: int | None = Field(default=None, ge=1, le=36)
    graduation_year: int | None = Field(default=None, ge=1900, le=2150)
    available_from: str | None = None
    minimum_compatibility: float = Field(default=0, ge=0, le=100, allow_inf_nan=False)
    unknown_for_review: bool = True


def _same_title(first: str, other: str) -> bool:
    return " ".join(re.findall(r"[\w+]+", first.casefold())) == " ".join(re.findall(r"[\w+]+", other.casefold()))


def _deadline_passed(item: Opportunity) -> bool:
    if not item.deadline:
        return False
    end = datetime.fromisoformat(item.deadline)
    return end < utcnow() if end.tzinfo else end.date() < utcnow().date()


def _permission(job: Job, permissions: tuple[BrowserPermission, ...]) -> BrowserPermission | None:
    return next((item for item in permissions if item.key == job.key and (job.apply_url or job.url) in {item.posting_url, item.entry_url}), None)


def _email_call(job: Job, employer: Employer) -> dict | None:
    from .mail_intelligence import SUSPICIOUS

    match = JOB_CONTACT.search(job.description)
    if not match or SUSPICIOUS.search(job.description):
        return None
    try:
        address = email_address(match[1])
    except ValueError:
        return None
    domain = address.rpartition("@")[2].casefold()
    approved = {item.casefold() for item in employer.recruiting_domains}
    if domain not in approved:
        return None
    end = min(len(job.description), match.end() + 900)
    return {"recipient": address, "source": job.url, "instruction": job.description[match.start():end], "status": "owner-review-required"}


class Hunter:
    def __init__(self, store: Store, fetch: Fetch = fetch_public):
        self.store, self.fetch = store, fetch
        self.ledger = ApplicantLedger(store)

    def employers(self) -> list[Employer]:
        return [Employer.model_validate(value) for value in self.store.private_settings("m8:employer:")]

    def register(self, employer: Employer) -> None:
        with self.store.worker():
            current = {row.id: row for row in self.employers()}
            if employer.parent and employer.parent not in current:
                raise Conflict("Review and register the parent employer separately first")
            seen = {employer.id}
            ancestor = employer.parent
            while ancestor:
                if ancestor in seen:
                    raise Conflict("The employer relationship contains a cycle")
                seen.add(ancestor)
                ancestor = current[ancestor].parent
            for row in current.values():
                if row.id == employer.id:
                    continue
                if {item.key for item in row.sources}.intersection(source.key for source in employer.sources):
                    raise Conflict("A reviewed source is already assigned to a different employer")
            self.store.set_private_setting("m8:employer:" + employer.id, employer.model_dump(mode="json"))

    def resolve(self, identity: str, *, job: Job | None = None) -> tuple[Employer | None, dict]:
        all_employers = self.employers()
        if job:
            matched = [row for row in all_employers if any(source_matches(source, job.url) for source in self._sources(row) if source.kind != "careers")]
            if not matched:
                host = urlsplit(job.url).hostname
                matched = [row for row in all_employers if host in {urlsplit(row.website).hostname, urlsplit(row.careers).hostname} and
                           (job.employer.casefold() in {row.name.casefold(), *(alias.casefold() for alias in row.aliases)} or job.employer.casefold() == host)]
        else:
            normalized = identity.strip().casefold()
            exact = next((row for row in all_employers if row.id == normalized), None)
            matched = [exact] if exact else [row for row in all_employers if normalized in {row.name.casefold(), *(alias.casefold() for alias in row.aliases),
                       urlsplit(row.website).hostname, urlsplit(row.careers).hostname}]
        if len(matched) != 1:
            return None, {"outcome": "ambiguous-employer" if matched else "unverified-employer", "candidates": [{"id": row.id, "name": row.name, "website": row.website} for row in matched]}
        return matched[0], {"outcome": "exact-employer", "employer": matched[0].id, "provenance": matched[0].provenance}

    def preferences(self) -> Preferences:
        ours = self.store.private_setting("m8:preferences")
        if ours is not None:
            return Preferences.model_validate(ours)
        default = self.store.private_setting("owner-preferences") or {}
        return Preferences(roles=tuple(Role(role) for role in default.get("roles", [])))

    @staticmethod
    def _sources(employer: Employer) -> tuple[Source, ...]:
        if employer.sources:
            return employer.sources
        family = recognize(employer.careers).family
        if family in {"greenhouse", "lever", "ashby", "smartrecruiters", "workday", "workable"}:
            try:
                return (Source(kind=family, url=employer.careers),)
            except ValueError:
                pass
        return (Source(kind="careers", url=employer.careers),)

    @staticmethod
    def _cache_key(employer: Employer, source: Source) -> str:
        return f"m8:feed:{employer.id}:{sha256(source.key.encode())[:24]}"

    def _posting_board(self, job: Job) -> Employer | None:
        proof = official(job.url) if job.url else None
        if not proof or proof[1] != job.key:
            return None
        board, _ = posting_path(job.url, proof[2])
        host = urlsplit(job.url).hostname
        if proof[2] == "greenhouse" and urlsplit(job.url).path == "/embed/job_app":
            host = "job-boards.greenhouse.io"
        root = f"https://{host}/{board}"
        try:
            source = Source(kind=str(proof[2]), url=root)
        except ValueError:
            return None
        employer = Employer(id="board-" + sha256(source.key.encode())[:20], name=job.employer if len(job.employer) >= 2 else board,
                            website=root, careers=root, sources=(source,), provenance=job.url, identity_basis="official-board-only")
        self.register(employer)
        return employer

    def _invalidate(self, record: Opportunity, previous: Opportunity) -> None:
        if record.digest() == previous.digest():
            return
        with self.store.connect(write=True) as db:
            urls = tuple(dict.fromkeys((record.job.url, previous.job.url, *record.aliases, *previous.aliases)))
            placeholders = ",".join("?" for _ in urls)
            rows = db.execute(f"SELECT * FROM applicant_jobs WHERE canonical=? OR url IN ({placeholders})", (record.job.key, *urls)).fetchall()
            for row in rows:
                if row["state"] in FINAL:
                    continue
                checklist = json.loads(unseal(row["checklist"]))
                if not checklist.get("posting"):
                    continue
                changes = record.job.apply_url != previous.job.apply_url
                owner = self.store.profile()
                old_job = Job.model_validate(checklist["posting"])
                updated = record.job.model_copy(update={"category": old_job.category})
                handoff = updated.apply_url or updated.url
                checklist = _artifact(owner, updated, updated.category, handoff)
                checklist["discovery_source"] = record.source_url
                checklist["discovery_digest"] = record.digest()
                db.execute("DELETE FROM applicant_grants WHERE app=?", (row["id"],))
                db.execute("UPDATE applicant_jobs SET draft=NULL,digest=NULL,checklist=? WHERE id=?", (seal(json.dumps(checklist, default=str).encode()), row["id"]))
                if changes or record.job.availability != Availability.ACTIVE:
                    level = Level.L0 if record.job.availability == Availability.CLOSED or not owner.revision else Level.L1
                    db.execute("UPDATE applicant_jobs SET permission=NULL,level=? WHERE id=?", (level, row["id"]))
                if row["reason"] != "owner-paused":
                    state = State.CLOSED if record.job.availability == Availability.CLOSED else State.APPLICATION_PREPARED
                    self.ledger._move(db, row["id"], state, "discovery-posting-changed-review-required")
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='live_applications'").fetchone():
                from .live_ledger import FINAL as LIVE_FINAL, LiveLedger

                for row in db.execute(f"SELECT id,state FROM live_applications WHERE fingerprint=? OR url IN ({placeholders})", (record.job.key, *urls)).fetchall():
                    if row["state"] not in LIVE_FINAL:
                        LiveLedger._invalidate(db, row["id"])
                        db.execute("UPDATE live_applications SET prepared=NULL,manifest=NULL WHERE id=?", (row["id"],))
                        LiveLedger._set(db, row["id"], State.CLOSED if record.job.availability == Availability.CLOSED else State.QUEUED,
                                        "discovery-posting-changed-review-required")
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mail_outbox'").fetchone():
                app_ids = tuple(row["id"] for row in rows)
                app_placeholders = ",".join("?" for _ in app_ids)
                db.execute("""UPDATE mail_outbox SET state='CANCELLED' WHERE job_key=? AND state IN
                           ('DRAFT_PREPARED','APPROVAL_REQUIRED','APPROVED','FAILED_RETRYABLE')""", (record.job.key,))
                if app_ids:
                    db.execute(f"""UPDATE mail_outbox SET state='CANCELLED' WHERE app IN ({app_placeholders}) AND state IN
                               ('DRAFT_PREPARED','APPROVAL_REQUIRED','APPROVED','FAILED_RETRYABLE')""", app_ids)

    def refresh(self, employer: Employer, *, now: datetime | None = None) -> dict:
        instant = now or utcnow()
        reports = []
        with self.store.worker():
            for source in self._sources(employer):
                key = self._cache_key(employer, source)
                existing = self.store.private_setting(key) or {}
                boundary = datetime.fromisoformat(existing["next"]) if existing.get("next") else None
                if boundary and boundary > instant:
                    reports.append({"source": source.key, "state": "cached" if existing.get("status") == "listed" else "backoff", "cached_status": existing.get("status"), "next": boundary.isoformat()})
                    continue
                result = list_openings(employer, source, self.fetch)
                known = {item.id: item for row in existing.get("records", ()) if (item := Opportunity.model_validate(row))}
                replacement = {row.id: row.model_copy(update={"verified_at": instant}) for row in result.openings}
                changes: dict[str, list[str]] = {"new": [], "changed": [], "closed": []}
                for identity, next_row in replacement.items():
                    if identity not in known:
                        changes["new"].append(identity)
                    elif next_row.digest() != known[identity].digest():
                        if next_row.job.availability == Availability.CLOSED:
                            changes["closed"].append(identity)
                        else:
                            changes["changed"].append(identity)
                        self._invalidate(next_row, known[identity])
                for identity, old in known.items():
                    if identity in replacement:
                        continue
                    if result.complete and old.job.availability != Availability.CLOSED:
                        changed = old.model_copy(update={"job": old.job.model_copy(update={"availability": Availability.CLOSED}), "verified_at": instant,
                                                         "availability_evidence": "Posting removed from a successfully retrieved complete public feed",
                                                         "publication_state": "removed"})
                        changes["closed"].append(identity)
                        self._invalidate(changed, old)
                        replacement[identity] = changed
                    else:
                        replacement[identity] = old
                failures = 0 if result.status == "listed" else min(8, int(existing.get("failures", 0)) + 1)
                interval = max(MIN_INTERVAL.total_seconds() * 2 ** min(failures, 5), result.retry_after)
                future = instant + timedelta(seconds=interval)
                cache = {"source_url": source.url, "source_key": source.key, "status": result.status, "failures": failures,
                         "next": future.isoformat(), "verified_at": instant.isoformat(), "records": [row.model_dump(mode="json") for row in replacement.values()]}
                self.store.set_private_setting(key, cache)
                reports.append({"source": source.key, "state": result.status, "complete": result.complete, "retrieved": len(result.openings),
                                "next": future.isoformat(), **changes})
        return {"employer": employer.id, "careers": employer.careers, "sources": reports}

    def opportunities(self, employer: Employer, *, now: datetime | None = None) -> list[Opportunity]:
        instant = now or utcnow()
        catalog: dict[str, Opportunity] = {}
        for item in self.store.private_settings(f"m8:feed:{employer.id}:"):
            valid = item["status"] == "listed"
            for value in item["records"]:
                opportunity = Opportunity.model_validate(value)
                if opportunity.job.availability == Availability.ACTIVE and (not valid or instant - opportunity.verified_at > MAX_FRESH):
                    opportunity = opportunity.model_copy(update={"job": opportunity.job.model_copy(update={"availability": Availability.UNKNOWN}),
                                                                 "availability_evidence": "Source unavailable or publication evidence is stale", "publication_state": "stale"})
                if _deadline_passed(opportunity):
                    opportunity = opportunity.model_copy(update={"job": opportunity.job.model_copy(update={"availability": Availability.CLOSED}),
                                                                 "availability_evidence": "Explicit application deadline has passed", "publication_state": "expired"})
                prior = catalog.get(opportunity.job.key)
                if prior:
                    choices = (prior, opportunity)
                    fresh = max(choices, key=lambda row: (row.source_confidence, row.verified_at, row.job.availability == Availability.CLOSED, bool(row.job.description)))
                    catalog[opportunity.job.key] = fresh.model_copy(update={"aliases": tuple(sorted(set(prior.aliases + opportunity.aliases)))})
                else:
                    catalog[opportunity.job.key] = opportunity
        return list(catalog.values())

    def _submitted(self, item: Opportunity) -> bool:
        with self.store.connect() as db:
            if any(foreign_attempt(db, table, item.job.key, item.aliases) for table in ("browser_attempts", "live_attempts", "mail_attempts")):
                return True
        from .sentinel import Target

        return any((row.job.key == item.job.key or row.job.url in item.aliases) and (row.submitted or row.state in {"SUBMITTED_UNVERIFIED", "SUBMISSION_VERIFIED"})
                   for value in self.store.private_settings("m7:target:") if (row := Target.model_validate(value)))

    def rank(self, employer: Employer, *, original: Job | None = None, preferences: Preferences | None = None, now: datetime | None = None) -> dict:
        preferences = preferences or self.preferences()
        owner = self.store.profile()
        catalog = self.opportunities(employer, now=now)
        recommendations: list[dict] = []
        excluded: list[dict] = []
        permitted = self.ledger.permissions()
        for item in catalog:
            job = item.job
            role = role_for(job)
            if original and (job.key == original.key or original.url in item.aliases):
                continue
            reason = ""
            if job.availability != Availability.ACTIVE:
                reason = item.publication_state if item.publication_state != "published" else job.availability.value
            elif self._submitted(item):
                reason = "prior-application-admission"
            elif employer.id in preferences.excluded_employers or employer.name.casefold() in {value.casefold() for value in preferences.excluded_employers}:
                reason = "employer preference"
            elif role and (role in preferences.excluded_roles or preferences.roles and role not in preferences.roles):
                reason = "role preference"
            analysis = extract(job)
            fit = evaluate(job, analysis, owner)
            if not reason and fit.eligibility == Outcome.NOT_SATISFIED:
                reason = "explicit eligibility mismatch"
            if not reason and fit.eligibility == Outcome.UNKNOWN and not preferences.unknown_for_review:
                reason = "eligibility requires review"
            if not reason and (fit.compatibility or 0) < preferences.minimum_compatibility:
                reason = "compatibility threshold"
            if reason:
                excluded.append({"id": item.id, "role": job.role, "reason": reason, "eligibility": fit.eligibility,
                                 "requirements": [decision.model_dump(mode="json") for decision in fit.requirements if decision.outcome == Outcome.NOT_SATISFIED]})
                continue
            prefer = []
            if item.location and any(name.casefold() in item.location.casefold() for name in preferences.locations):
                prefer.append("matches a preferred location")
            if item.remote in preferences.remote:
                prefer.append("matches a preferred work arrangement")
            if item.employment_type.casefold().replace("-", "").replace(" ", "") in {value.casefold().replace("-", "").replace(" ", "") for value in preferences.employment}:
                prefer.append("matches a preferred employment type")
            if employer.id in preferences.preferred_employers:
                prefer.append("matches a preferred employer")
            if preferences.internship_months is not None and any(criterion.category == "duration_months" and criterion.value == preferences.internship_months for criterion in analysis.criteria):
                prefer.append("matches the preferred internship length")
            if preferences.graduation_year is not None and any(criterion.category == "graduation_year" and isinstance(criterion.value, tuple) and str(preferences.graduation_year) in criterion.value for criterion in analysis.criteria):
                prefer.append("matches the configured graduation year")
            start = re.search(r"\b(?:start date\s*:|starts? on)\s*(\d{4}-\d{2}-\d{2})\b", job.description, re.I)
            if preferences.available_from and start:
                try:
                    if datetime.fromisoformat(preferences.available_from).date() <= datetime.fromisoformat(start[1]).date():
                        prefer.append("matches the configured start date")
                except ValueError:
                    pass
            similar = [row.id for row in catalog if row.id != item.id and _same_title(row.job.role, job.role)]
            level, permission_reason = capability(_permission(job, permitted), owner.revision)
            recommendations.append({"opportunity": item.model_dump(mode="json"), "analysis": analysis.model_dump(mode="json"), "fit": fit.model_dump(mode="json"),
                                    "eligibility": fit.eligibility, "recommendation": "eligible" if fit.eligibility == Outcome.SATISFIED else "review eligibility",
                                    "role_priority": preferences.role_priority.get(role, 0) if role else 0, "preference_matches": prefer,
                                    "level": level, "capability_reason": permission_reason, "possible_duplicates": similar,
                                    "why": [item.availability_evidence, fit.review, *prefer], "email_application": _email_call(job, employer)})
        recommendations.sort(key=lambda row: (row["eligibility"] == Outcome.SATISFIED, row["role_priority"], len(row["preference_matches"]),
                                             row["fit"]["compatibility"] or 0, row["opportunity"]["published"] or "", row["opportunity"]["id"]), reverse=True)
        return {"employer": employer.id, "careers": employer.careers, "recommendations": recommendations, "excluded": excluded,
                "outcome": "alternatives-available" if recommendations else "no-verified-suitable-alternatives"}

    def company(self, identity: str, *, include_related: bool = False, refresh: bool = True) -> dict:
        employer, proof = self.resolve(identity)
        if not employer:
            return proof
        result = {**proof, **self.rank(employer)} if not refresh else {**proof, "retrieval": self.refresh(employer), **self.rank(employer)}
        if include_related:
            related = [row for row in self.employers() if row.id == employer.parent or row.parent == employer.id or employer.parent and row.parent == employer.parent and row.id != employer.id]
            result["related_employers"] = [{"relationship": "parent" if row.id == employer.parent else "subsidiary" if row.parent == employer.id else "related",
                                            **self.company(row.id, refresh=refresh)} for row in related[:6]]
        return result

    def alternatives(self, app: str, *, include_related: bool = False, only_alternatives: bool = True,
                     also_when_open: bool = False) -> dict:
        review = self.ledger.review(app)
        plan = review["checklist"]
        if not plan.get("posting"):
            raise Conflict("This application has no retained opportunity record")
        job = Job.model_validate(plan["posting"])
        fit = evaluate(job, extract(job), self.store.profile())
        origin = {"application": app, "availability": job.availability, "eligibility": fit.eligibility,
                  "requirements": [row.model_dump(mode="json") for row in fit.requirements if row.outcome != Outcome.SATISFIED], "handoff": plan["handoff_url"]}
        employer, proof = self.resolve(job.employer, job=job)
        if not also_when_open and job.availability not in {Availability.CLOSED, Availability.INACCESSIBLE} and fit.eligibility != Outcome.NOT_SATISFIED:
            email = _email_call(job, employer) if employer else None
            disposition = ("email-application-review" if email else "manual-handoff" if review["application"]["level"] in {Level.L0, Level.L1}
                      else "prepare-original")
            prepared = [] if only_alternatives else analyze_batch(self.ledger, [review["application"]], prepare=True)
            return {**origin, **proof, "outcome": disposition, "prepared": prepared, "email_application": email, "reason": "Original opportunity retains its recorded availability"}
        if not employer:
            if proof["outcome"] == "unverified-employer":
                employer = self._posting_board(job)
                if employer:
                    proof = {"outcome": "exact-public-board", "employer": employer.id, "provenance": job.url}
            if not employer:
                return {**origin, **proof, "recommendations": []}
        result = {**origin, **proof, "retrieval": self.refresh(employer), **self.rank(employer, original=job)}
        if include_related:
            result["related_employers"] = self.company(employer.id, include_related=True, refresh=False).get("related_employers", [])
        return result

    def prepare(self, identity: str) -> dict:
        for employer in self.employers():
            ranking = self.rank(employer)
            for record in ranking["recommendations"]:
                item = Opportunity.model_validate(record["opportunity"])
                if item.id == identity:
                    owner = self.store.profile()
                    job = item.job
                    permission = _permission(job, self.ledger.permissions())
                    level, reason = capability(permission, owner.revision)
                    plan = _artifact(owner, job, role_for(job), job.apply_url or job.url)
                    plan.update({"discovery_source": item.source_url, "discovery_digest": item.digest(), "email_application": record.get("email_application")})
                    value = self.ledger.add(str(uuid4()), job.key, job.url, permission, level,
                                            State.APPLICATION_PREPARED if owner.revision else State.JOB_EXTRACTED, reason, plan)
                    return {**value, "opportunity": identity, "eligibility": record["eligibility"], "email_application": record.get("email_application")}
        raise Conflict("Review a current public opportunity before preparing it")

    def watch(self, employer_id: str, minutes: int, roles: tuple[Role, ...] = ()) -> dict:
        employer, _ = self.resolve(employer_id)
        if not employer or not 30 <= minutes <= 10080:
            raise ValueError("Choose a reviewed employer and an interval of 30 minutes to 7 days")
        row = {"employer": employer.id, "minutes": minutes, "roles": roles, "next": utcnow().isoformat()}
        self.store.set_private_setting("m8:watch:" + employer.id, row)
        return row

    def refresh_watches(self, *, now: datetime | None = None) -> list[dict]:
        instant = now or utcnow()
        results = []
        for row in self.store.private_settings("m8:watch:")[:20]:
            if datetime.fromisoformat(row["next"]) > instant:
                continue
            employer, _ = self.resolve(row["employer"])
            if employer:
                retrieval = self.refresh(employer, now=instant)
                outcomes = self.preferences()
                if row["roles"]:
                    outcomes = outcomes.model_copy(update={"roles": tuple(Role(role) for role in row["roles"])})
                results.append({"retrieval": retrieval, **self.rank(employer, preferences=outcomes, now=instant)})
                self.store.set_private_setting("m8:watch:" + employer.id, {**row, "next": (instant + timedelta(minutes=row["minutes"])).isoformat()})
        return results
