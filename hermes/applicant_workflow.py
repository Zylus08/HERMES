"""Mixed-capability intake, offline preparation, and manual handoff."""

from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from .adapters import ADAPTERS
from .applicant_ledger import ApplicantLedger
from .applicant_packet import private_export
from .applicant_policy import BrowserBlocked, BrowserPermission, Level
from .career_documents import generate, recommend
from .candidate import match_job, select_resume
from .job_intelligence import evaluate, extract, role_for
from .models import Availability, CandidateProfile, Job, Role, State, Weights
from .portal_catalog import recognize
from .resolver import Resolution, resolve, sanitize
from .security import RemoteUnavailable, UnsafeURL, sha256


BASICS = {"name", "name.first", "name.last", "email", "phone", "address.city", "availability.start", "portfolio.url", "github.url", "linkedin.url"}


def capability(permission: BrowserPermission | None, revision: int) -> tuple[Level, str]:
    if not revision:
        return Level.L0, "opportunity-only-owner-profile-required"
    if permission is None or not permission.current or "fill" not in permission.operations:
        return Level.L1, "local-preparation-manual-handoff-browser-permission-unavailable"
    if "submit" not in permission.operations:
        return Level.L2, "browser-fill-eligible-after-owner-approval-manual-submission"
    return Level.L3, "browser-submit-eligible-after-current-manifest-owner-approval"


def _unrecognized_job(url: str, key: str, employer: str, role: Role | None) -> Job:
    return Job(platform="tenant-static", key=key, url=url, employer=employer,
               role=role.value if role else "Role awaiting review", category=role, availability=Availability.UNKNOWN)


def _artifact(owner: CandidateProfile, job: Job, role: Role | None, handoff: str, weights: Weights | None = None,
              description_origin: str = "public-listing") -> dict:
    job = job.model_copy(update={"category": role or role_for(job)})
    role = job.category
    facts = owner.general_facts()
    resume = select_resume(owner, role) if role is not None else None
    fit = match_job(job, owner, Weights())
    verified = [{"key": item.key, "value": item.value, "fact_id": str(item.id)} for item in facts.values()
                if item.key in BASICS and item.sensitivity != "sensitive"]
    supporting = facts.get("skills")
    draft = None
    if supporting and isinstance(supporting.value, tuple) and supporting.value and supporting.sensitivity != "sensitive":
        draft = {"text": "My technical skills include " + ", ".join(supporting.value[:8]) + ".", "fact_ids": [str(supporting.id)]}
    exact_answers = [answer.model_dump(mode="json", include={"question", "answer", "category", "facts"}) for answer in owner.answers
                     if answer.scope == job.key and answer.sensitivity != "sensitive"
                     and set(answer.facts) <= {fact.id for fact in owner.facts if fact.current() and fact.sensitivity != "sensitive"}]
    missing = sorted({"name", "email"} - facts.keys())
    unresolved = [*missing, *fit.hard_unknown]
    if role is None:
        unresolved.append("Choose the target role for résumé selection")
    elif resume is None:
        unresolved.append("Register a verified résumé for the target role")
    if not job.requirements:
        unresolved.append("Review source job requirements and any uncertain interpretations")
    analysis = extract(job)
    match = evaluate(job, analysis, owner, weights=weights)
    verified_ids = {item.id for item in facts.values() if item.sensitivity != "sensitive"}
    exact_answers = [row for row in exact_answers if set(row["facts"]) <= {str(identity) for identity in verified_ids}]
    drafts = [generate(job, analysis, owner, match, kind="cover-letter", length="short").model_dump(mode="json")] if owner.revision and job.description else []
    documents = list(dict.fromkeys(str(item.value) for item in analysis.criteria if item.category == "document"))
    return {"posting": job.model_dump(mode="json"), "portal_family": recognize(handoff).family, "handoff_url": handoff,
            "profile_revision": owner.revision, "description_origin": description_origin,
            "selected_role": role, "resume": resume.model_dump(mode="json") if resume else None, "facts": verified,
            "reviewed_job_answers": exact_answers, "draft_for_review": draft, "match": fit.model_dump(mode="json"),
            "analysis": analysis.model_dump(mode="json"), "intelligence": match.model_dump(mode="json"),
            "resume_recommendation": recommend(job, owner, match), "supporting_drafts": drafts,
            "required_documents": documents or ["Review the portal’s document requirements"],
            "compatibility_assessed": any(item.priority != "information" for item in analysis.criteria) or bool(job.requirements),
            "unresolved": list(dict.fromkeys([*unresolved, *match.missing_information])), "candidate_data_transmitted": False}


def intake(ledger: ApplicantLedger, sources: list[str], *, role: Role | None = None,
           resolver: Callable[[str], Resolution] = resolve, lookup: Callable | None = None) -> dict:
    if not 1 <= len(sources) <= 1000:
        raise ValueError("Provide 1–1000 applicant links")
    batch = str(uuid4())
    profile = ledger.store.profile()
    preferences = ledger.store.private_setting("owner-preferences") or {}
    target_roles = preferences.get("roles", [])
    selected = role or (Role(target_roles[0]) if len(target_roles) == 1 else None)
    permissions = ledger.permissions()
    apps = []
    for source in sources:
        try:
            selected_role: Role | None
            link = sanitize(source)
            permission = next((item for item in permissions if link in {item.posting_url, item.entry_url}), None)
            if permission:
                offer = _unrecognized_job(permission.posting_url, permission.key, permission.employer, permission.role)
                handoff = permission.entry_url
                selected_role = permission.role
            else:
                opportunity = resolver(link)
                handoff = opportunity.official_url or opportunity.url
                if opportunity.platform and opportunity.official_url:
                    offer = (lookup or (lambda platform, url: ADAPTERS[platform].lookup(url)))(opportunity.platform, opportunity.official_url)
                    if offer.apply_url:
                        handoff = offer.apply_url
                else:
                    posting = opportunity.posting or {}
                    offer = _unrecognized_job(handoff, opportunity.canonical_key, posting.get("employer") or urlsplit(handoff).hostname or "Employer", selected)
                    offer = offer.model_copy(update={"role": posting.get("role", offer.role), "description": posting.get("description", ""), "apply_url": handoff})
                    status = {"EXPIRED": Availability.CLOSED, "AUTHENTICATION_REQUIRED": Availability.AUTHENTICATION,
                              "RETRYABLE": Availability.TEMPORARY, "INACCESSIBLE": Availability.INACCESSIBLE, "ACCESS_BLOCKED": Availability.INACCESSIBLE}
                    if opportunity.state in status:
                        offer = offer.model_copy(update={"availability": status[opportunity.state]})
                selected_role = selected
                permission = next((item for item in permissions if item.key == offer.key), None)
            level, reason = capability(permission, profile.revision)
            state = State.APPLICATION_PREPARED if profile.revision else State.JOB_EXTRACTED
            if offer.availability == Availability.CLOSED:
                level, state, reason = Level.L0, State.CLOSED, "opening-reported-closed"
            elif offer.availability == Availability.AUTHENTICATION:
                state, reason = State.AUTHENTICATION_REQUIRED, "posting-requires-owner-authentication"
            elif offer.availability == Availability.TEMPORARY:
                state, reason = State.FAILED_RETRYABLE, "posting-temporarily-unavailable"
            apps.append(ledger.add(batch, offer.key, offer.url, permission, level, state, reason, _artifact(profile, offer, selected_role, handoff)))
        except (UnsafeURL, RemoteUnavailable, BrowserBlocked) as error:
            # Never echo the raw rejected input, which can contain credential fragments.
            apps.append({"result": "blocked", "level": Level.L0, "reason": str(error)})
    return {"batch": batch, "applications": apps}


def analyze_batch(ledger: ApplicantLedger, rows: list[dict], *, prepare: bool = False, weights: Weights | None = None,
                  description: str | None = None, role: Role | None = None, provider=None) -> list[dict]:
    if description is not None and len(rows) != 1:
        raise ValueError("A description file must be scoped to one applicant ID")
    owner = ledger.store.profile()
    results = []
    for row in rows:
        identity = row["id"]
        try:
            old = ledger.review(identity)["checklist"]
            if not old.get("posting"):
                raise BrowserBlocked("Posting preparation is unavailable after data deletion")
            job = Job.model_validate(old["posting"])
            target_role = job.category
            origin = old.get("description_origin", "previously-stored")
            if role:
                if row["permission"] and ledger.permission(identity).role != role:
                    raise BrowserBlocked("The selected role differs from this application’s reviewed permission")
                target_role = role
            if description is not None:
                job = job.model_copy(update={"description": description})
                origin = "owner-supplied"
            if target_role != job.category:
                job = job.model_copy(update={"category": target_role})
            if prepare:
                updated = _artifact(owner, job, target_role, old["handoff_url"], weights, origin)
                if association := old.get("axon_association"):
                    updated["axon_association"] = association
                invalidate = old["profile_revision"] != owner.revision or old["posting"] != updated["posting"]
                ledger.refresh_checklist(identity, updated, invalidate=invalidate)
                result = {key: updated[key] for key in ("analysis", "intelligence", "resume", "unresolved", "required_documents")}
            else:
                analysis = extract(job, provider if origin == "public-listing" else None)
                match = evaluate(job, analysis, owner, weights=weights)
                result = {"analysis": analysis.model_dump(mode="json"), "intelligence": match.model_dump(mode="json")}
            results.append({"id": identity, "result": "prepared" if prepare else "matched", **result})
        except (BrowserBlocked, ValueError) as error:
            results.append({"id": identity, "result": "blocked", "reason": str(error)})
    return results


def export_resume(ledger: ApplicantLedger, app: str, target: Path) -> dict:
    plan = ledger.review(app)["checklist"]
    current = ledger.store.profile()
    chosen = plan.get("resume")
    if not chosen or current.revision != plan.get("profile_revision"):
        raise BrowserBlocked("No current reviewed résumé is selected for the local handoff")
    match = next((item for item in current.resumes if str(item.id) == chosen["id"] and item.sha256 == chosen["sha256"]), None)
    if match is None:
        raise BrowserBlocked("The selected résumé is no longer registered in the current owner profile")
    data = ledger.store.asset(match)
    if sha256(data) != match.sha256 or target.suffix.casefold() != ".pdf":
        raise BrowserBlocked("The registered PDF or export destination cannot be verified")
    with private_export(target, ledger).open("xb") as file:
        file.write(data)
    return {"exported": str(target), "sha256": match.sha256}
