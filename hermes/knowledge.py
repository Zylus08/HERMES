"""Stage evidence and add owner-reviewed claims to the versioned candidate profile."""

import json
import re
from collections import Counter
from pathlib import Path
from uuid import UUID

from pydantic import Field, ValidationError

from .models import CandidateProfile, DocumentEvidence, EvidenceLink, Fact, FactValue, Model, utcnow
from .store import Conflict, Store


CATEGORIES = frozenset({"education", "course", "research", "publication", "patent", "internship", "employment", "opensource",
                        "project", "language", "framework", "algorithm", "systems", "leadership", "competition", "certification",
                        "award", "portfolio", "github", "skills", "experience", "name", "email", "phone", "address", "availability",
                        "career", "work_authorization", "screening"})
KEY = re.compile(r"[a-z][a-z0-9_.-]{0,79}\Z")
LINKED_HEADINGS = {"education": "education", "work experience": "employment", "employment": "employment", "projects": "project",
                   "research": "research", "internships": "internship", "publications": "publication", "certifications": "certification",
                   "awards": "award", "skills": "skills", "courses": "course", "leadership": "leadership"}
ALIAS = {"full name": "name", "technical skills": "skills", "phone number": "phone", "gpa": "education.gpa", "university": "education.school",
         "institution": "education.school", "degree": "education.degree", "graduation year": "education.graduation_year",
         "job title": "employment.title", "company": "employment.company", "github repository": "github.url", "portfolio": "portfolio.url"}
METRIC = re.compile(r"\b\d+(?:\.\d+)?\s*(?:%|percent\b|x\b|×|million\b|billion\b|ms\b|requests/s\b)", re.I)
AMBIGUOUS = re.compile(r"\b(?:approximately|estimated|roughly|some|various|many|possibly|tbd)\b|\?", re.I)
INSTRUCTION = re.compile(r"ignore .*instruction|system prompt|developer message|send .*https?://|override .*approval|run javascript", re.I)


class ProposedFact(Model):
    key: str = Field(pattern=KEY)
    value: FactValue
    context: str = Field(default="general", min_length=1, max_length=150)
    origin: DocumentEvidence
    findings: tuple[str, ...] = ()


def _claim(key: str, value: object, line: int, excerpt: str, document: dict, context: str = "general", pointer: str | None = None) -> ProposedFact | None:
    if not KEY.fullmatch(key) or key.partition(".")[0] not in CATEGORIES or value is None or value == "":
        return None
    if isinstance(value, str):
        if len(value) > 1200 or any(ord(char) < 32 and char not in "\n\t" for char in value):
            return None
        if key == "skills":
            value = tuple(part.strip() for part in re.split(r"[,;]", value) if part.strip())
        elif key.endswith((".years", "_year", "_months")) and re.fullmatch(r"\d{1,4}(?:\.\d+)?", value):
            value = float(value) if "." in value else int(value)
    if isinstance(value, (tuple, list)) and (not 1 <= len(value) <= 60 or any(not isinstance(part, str) or len(part) > 200 for part in value)):
        return None
    findings = []
    if INSTRUCTION.search(str(value)):
        findings.append("instruction-like-text")
    if METRIC.search(str(value)):
        findings.append("metric-needs-independent-evidence")
    if AMBIGUOUS.search(str(value)):
        findings.append("ambiguous-claim")
    if key.endswith((".start", ".end", ".graduation")) and not re.fullmatch(r"\d{4}(?:-\d{2}(?:-\d{2})?)?", str(value)):
        findings.append("imprecise-date")
    try:
        origin = DocumentEvidence(document=document["source"], sha256=document["sha256"], line=line, excerpt=excerpt.strip()[:1800], json_pointer=pointer)
        return ProposedFact.model_validate({"key": key, "value": value, "context": context, "origin": origin, "findings": findings})
    except ValidationError:
        return None


def proposed(document: dict) -> list[ProposedFact]:
    lines = document["text"].splitlines()
    source = document["source"].casefold()
    claims = []
    if source.endswith(".json"):
        data = json.loads(document["text"])
        facts = data.get("facts", ()) if isinstance(data, dict) else data
        if isinstance(facts, list):
            cursor = 0
            for index, row in enumerate(facts[:500]):
                if not isinstance(row, dict) or not isinstance(row.get("key"), str):
                    continue
                key = row["key"]
                token = json.dumps(key, ensure_ascii=False)
                cursor = next((i for i in range(cursor, len(lines)) if '"key"' in lines[i] and token in lines[i]), cursor)
                value = row.get("value")
                pointer = f"/facts/{index}/value" if isinstance(data, dict) else f"/{index}/value"
                claims.append(_claim(key, value, cursor + 1, f"{key}: {json.dumps(value, ensure_ascii=False)}", document,
                                     str(row.get("context", "general")), pointer))
                cursor += 1
        if isinstance(data, dict):
            repositories = data.get("repositories", [])
            if isinstance(repositories, list):
                for index, repo in enumerate(repositories[:100]):
                    if not isinstance(repo, dict):
                        continue
                    for key in ("name", "description", "html_url", "language", "topics"):
                        value = repo.get(key)
                        needle = f'"{key}": {json.dumps(value, ensure_ascii=False)}'
                        line = next((i for i, txt in enumerate(lines, 1) if needle in txt), 1)
                        claims.append(_claim(f"github.{index}.{key}", value, line, needle, document, pointer=f"/repositories/{index}/{key}"))
            if "facts" not in data and "repositories" not in data:
                for key, value in list(data.items())[:100]:
                    token = json.dumps(key, ensure_ascii=False) + ":"
                    line = next((i for i, txt in enumerate(lines, 1) if txt.strip().startswith(token)), 1)
                    pointer = "/" + key.replace("~", "~0").replace("/", "~1")
                    claims.append(_claim(ALIAS.get(key.casefold(), key.casefold()), value, line, f"{key}: {value}", document, pointer=pointer))
    else:
        group = ""
        entries: Counter[str] = Counter()
        for line, raw in enumerate(lines[:20_000], 1):
            value = re.sub(r"^\s*(?:#+\s*|[-*•]\s+)", "", raw).strip().strip("*")
            if not value:
                continue
            if value.rstrip(":").casefold() in LINKED_HEADINGS:
                group = LINKED_HEADINGS[value.rstrip(":").casefold()]
                continue
            label, marker, text = value.partition(":")
            key = ALIAS.get(label.casefold().strip(), label.casefold().strip())
            if marker and key.partition(".")[0] in CATEGORIES:
                claims.append(_claim(key, text.strip(), line, raw, document))
            elif group:
                position = entries[group]
                entries[group] += 1
                claims.append(_claim("skills" if group == "skills" else f"{group}.{position}.summary", value, line, raw, document))
            if len(claims) >= 500:
                break
    return [item for item in claims if item is not None]


def _equal(a: FactValue, b: FactValue) -> bool:
    if isinstance(a, str) and isinstance(b, str):
        return " ".join(a.casefold().split()) == " ".join(b.casefold().split())
    if isinstance(a, tuple) and isinstance(b, tuple):
        return {part.casefold() for part in a} == {part.casefold() for part in b}
    return type(a) is type(b) and a == b


def review(store: Store, stage: str, profile: CandidateProfile | None = None) -> dict:
    profile = profile or store.profile()
    data = store.staged(stage)
    claims = proposed(data)
    current = {(fact.key, fact.context): fact for fact in profile.facts if fact.current()}
    rows = []
    for index, item in enumerate(claims, 1):
        previous = current.get((item.key, item.context))
        peer_indexes = [i for i, peer in enumerate(claims, 1) if i != index and (item.key, item.context) == (peer.key, peer.context)]
        conflicts = [i for i in peer_indexes if not _equal(claims[i - 1].value, item.value)]
        duplicate = previous is not None and _equal(previous.value, item.value)
        rows.append({"index": index, "claim": item.model_dump(mode="json"), "existing_fact": str(previous.id) if previous else None,
                     "disposition": "duplicate" if duplicate else "conflict" if previous or conflicts else "proposed",
                     "other_conflicts": conflicts, "other_duplicates": [i for i in peer_indexes if i not in conflicts]})
    return {"stage": stage, "document": data["source"], "sha256": data["sha256"], "profile_revision": profile.revision, "claims": rows}


def approve(store: Store, stage: str, indexes: list[int], replace: set[int], revision: int) -> dict:
    profile = store.profile()
    if profile.revision != revision:
        raise Conflict("Candidate profile changed. Review the staged document again")
    report = review(store, stage, profile)
    if not indexes or len(indexes) != len(set(indexes)) or not replace <= set(indexes) or any(not 1 <= i <= len(report["claims"]) for i in indexes):
        raise ValueError("Select unique claim indexes from the current review")
    keys = set()
    additions: list[Fact] = []
    withdrawn: set[UUID] = set()
    for index in indexes:
        row = report["claims"][index - 1]
        claim = ProposedFact.model_validate(row["claim"])
        pair = (claim.key, claim.context)
        if pair in keys or row["disposition"] == "duplicate" or row["disposition"] == "conflict" and index not in replace:
            raise Conflict("Choose one claim per key and explicitly resolve any conflict")
        if claim.findings:
            raise Conflict("Claims with unresolved findings require a clearer source or separate owner verification")
        keys.add(pair)
        if row["existing_fact"]:
            withdrawn.add(UUID(row["existing_fact"]))
        additions.append(Fact(key=claim.key, value=claim.value, context=claim.context, source=f"Reviewed document {claim.origin.document}"[:300],
                              evidence=claim.origin, verified=True, verified_at=utcnow(),
                              sensitivity="sensitive" if claim.key.startswith(("work_authorization.", "screening.legal")) else "personal"))
    facts = tuple(fact for fact in profile.facts if fact.id not in withdrawn)
    saved = store.save_profile(profile.model_copy(update={"facts": (*facts, *additions),
        "answers": tuple(item for item in profile.answers if not withdrawn.intersection(item.facts)),
        "links": tuple(link for link in profile.links if not withdrawn.intersection((link.source, link.target))) }))
    return {"profile_revision": saved.revision, "approved": [fact.model_dump(mode="json") for fact in additions]}


def link(store: Store, edge: EvidenceLink) -> dict:
    profile = store.profile()
    verified = {fact.id for fact in profile.facts if fact.current()}
    if not {edge.source, edge.target} <= verified or edge.source == edge.target:
        raise Conflict("Link two distinct current, verified candidate facts")
    saved = store.save_profile(profile.model_copy(update={"links": (*profile.links, edge)})) if edge not in profile.links else profile
    return {"profile_revision": saved.revision, "link": edge.model_dump(mode="json")}


def readiness(store: Store) -> dict:
    profile = store.profile()
    facts = [fact for fact in profile.facts if fact.current()]
    return {"profile_revision": profile.revision, "verified_by_category": dict(Counter(fact.key.partition(".")[0] for fact in facts)),
            "verified_with_document_provenance": sum(fact.evidence is not None for fact in facts), "verified_sources": len({fact.source for fact in facts}),
            "links": len(profile.links), "resume_roles": sorted({role for asset in profile.resumes for role in asset.roles}),
            "missing": sorted({"name", "email"} - profile.general_facts().keys())}
