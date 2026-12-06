"""Generate review-only drafts using current candidate evidence and cited posting text."""

import json
import re
from typing import Literal
from uuid import UUID, uuid4

from .job_intelligence import Fit, JobAnalysis, role_for, verified
from .knowledge import INSTRUCTION
from .models import CandidateProfile, Fact, Job, Model
from .security import sha256
from .store import Store


Kind = Literal["resume", "cover-letter", "motivation", "research-interest", "why-company", "why-role", "project", "technical",
               "leadership", "internship", "outreach"]
KINDS = ("resume", "cover-letter", "motivation", "research-interest", "why-company", "why-role", "project", "technical", "leadership", "internship", "outreach")


class DraftLine(Model):
    text: str
    kind: Literal["candidate-evidence", "employer-evidence", "expression-of-interest"]
    fact_ids: tuple[UUID, ...] = ()
    source: str | None = None
    source_sha256: str | None = None
    start: int | None = None
    end: int | None = None


class ReviewDraft(Model):
    id: UUID
    kind: Kind
    job: str
    revision: int
    sha256: str
    text: str
    lines: tuple[DraftLine, ...]
    disposition: Literal["review-only"] = "review-only"


TITLES = {"resume": "Résumé", "cover-letter": "Cover letter", "motivation": "Motivation statement", "research-interest": "Research interests",
          "why-company": "Interest in the employer", "why-role": "Interest in the role", "project": "Relevant project", "technical": "Technical experience",
          "leadership": "Leadership example", "internship": "Internship response", "outreach": "Recruiter outreach"}
FOCUS = {"research-interest": ("research", "publication", "course"), "project": ("project", "opensource", "github"),
         "technical": ("skills", "language", "framework", "project", "employment"), "leadership": ("leadership",),
         "internship": ("internship", "education", "project"), "resume": ("skills", "project", "research", "employment", "education", "certification")}
CLAIMS = {"skills": "Technical skills", "education": "Education", "research": "Research", "project": "Project", "employment": "Experience",
          "internship": "Internship", "opensource": "Open-source work", "leadership": "Leadership", "publication": "Publication", "course": "Coursework",
          "github": "Repository", "algorithm": "Algorithms", "framework": "Framework", "language": "Programming language", "systems": "Systems",
          "certification": "Credential", "award": "Award", "competition": "Competition", "patent": "Patent", "portfolio": "Portfolio"}


def recommend(job: Job, profile: CandidateProfile, fit: Fit) -> dict:
    role = role_for(job)
    exact = next((resume for resume in profile.resumes if role and role in resume.roles), None)
    facts = verified(profile)
    relevance = set(fit.supporting_facts)
    def order(fact: Fact) -> tuple[bool, bool, str]:
        return fact.id not in relevance, fact.id not in fit.relevant_projects, fact.key

    ranked = sorted((fact for fact in facts.values() if fact.key.partition(".")[0] in CLAIMS and _usable(fact)), key=order)
    return {"target_role": role, "resume": exact.model_dump(mode="json") if exact else None,
            "selection_reason": "Reviewed résumé registered for the target role" if exact else "Select and register an approved PDF for this role",
            "registered_options": [{"id": str(item.id), "label": item.label, "roles": item.roles} for item in profile.resumes],
            "section_order": tuple(dict.fromkeys(CLAIMS[item.key.partition(".")[0]] for item in ranked)),
            "claims": [fact.model_dump(mode="json") for fact in ranked[:30]],
            "project_priority": [str(fact.id) for fact in ranked if fact.key.startswith(("project.", "research."))][:15],
            "skill_priority": [str(fact.id) for fact in ranked if fact.key == "skills" or fact.key.endswith(".skills")][:15]}


def _usable(fact: Fact) -> bool:
    value = ", ".join(fact.value) if isinstance(fact.value, tuple) else str(fact.value)
    return bool(value.strip()) and len(value) <= 600 and not INSTRUCTION.search(value) and not re.search(r"[\x00-\x1f]", value)


def generate(job: Job, analysis: JobAnalysis, profile: CandidateProfile, fit: Fit, kind: Kind, *, tone: str = "formal",
             length: str = "standard", depth: str = "general", language: str = "en") -> ReviewDraft:
    if tone not in {"formal", "direct"} or length not in {"short", "standard", "detailed"} or depth not in {"general", "technical"} or language not in {"en", "fr"}:
        raise ValueError("Choose a supported draft option")
    role = job.role if job.role and not INSTRUCTION.search(job.role) else "the advertised position"
    employer = job.employer if job.employer and not INSTRUCTION.search(job.employer) else "the employer"
    role, employer = (" ".join(value.split())[:160] for value in (role, employer))
    lines: list[DraftLine] = []
    if kind != "resume":
        connector = "I’m interested in" if tone == "direct" else "I am applying for" if kind == "cover-letter" else "I would like to discuss"
        sentence = f"{connector} the {role} role at {employer}." if language == "en" else f"Je souhaite échanger au sujet du poste {role} chez {employer}."
        lines.append(DraftLine(text=sentence, kind="expression-of-interest"))
        detail = next((item for item in analysis.criteria if item.category in {"responsibility", "research"} and len(item.text) <= 240
                       and not INSTRUCTION.search(item.text)), None)
        if detail and kind in {"cover-letter", "why-company", "why-role", "research-interest", "motivation", "internship"}:
            introduction = "The posting highlights" if language == "en" else "L’offre indique"
            lines.append(DraftLine(text=f'{introduction} « {detail.text} »', kind="employer-evidence", source=analysis.source, source_sha256=analysis.source_sha256,
                                   start=detail.start, end=detail.end))
    applicable = FOCUS.get(kind, tuple(CLAIMS))
    evidence = [fact for fact in verified(profile).values() if _usable(fact) and fact.key.partition(".")[0] in applicable]
    relevant = set(fit.supporting_facts)
    focused = {"skills", "project", "algorithm", "framework", "research", "systems", "language"}
    evidence.sort(key=lambda fact: (fact.id not in relevant, depth == "technical" and fact.key.partition(".")[0] not in focused,
                                   applicable.index(fact.key.partition(".")[0]), fact.key))
    if kind == "resume":
        name = verified(profile).get("name")
        if name and _usable(name):
            lines.append(DraftLine(text=str(name.value), kind="candidate-evidence", fact_ids=(name.id,)))
    selections = {"short": 2, "standard": 5, "detailed": 10}[length]
    # Render original verified values verbatim. Prefixes describe the record category only.
    for fact in evidence[:selections]:
        label = CLAIMS[fact.key.partition(".")[0]] if language == "en" else "Élément vérifié"
        value = ", ".join(fact.value) if isinstance(fact.value, tuple) else str(fact.value)
        lines.append(DraftLine(text=f"{label} — {value}", kind="candidate-evidence", fact_ids=(fact.id,)))
    identity = uuid4()
    title = TITLES[kind] if language == "en" else "Brouillon à vérifier"
    text = "\n\n".join([title, *(line.text for line in lines)])
    content = [str(identity), kind, job.key, profile.revision, text, [line.model_dump(mode="json") for line in lines]]
    digest = sha256(json.dumps(content, ensure_ascii=False, sort_keys=True).encode())
    return ReviewDraft(id=identity, kind=kind, job=job.key, revision=profile.revision, sha256=digest, text=text, lines=tuple(lines))


def save(store: Store, draft: ReviewDraft) -> dict:
    payload = draft.model_dump(mode="json")
    store.set_private_setting(f"m6-draft:{draft.id}", payload)
    return payload
