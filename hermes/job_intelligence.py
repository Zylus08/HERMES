"""Source-grounded requirement extraction and conservative compatibility analysis."""

import math
import re
from collections import defaultdict
from enum import StrEnum
from typing import Literal
from uuid import UUID

from .adapters import plain_html
from .knowledge import INSTRUCTION
from .models import CandidateProfile, Fact, FactValue, Job, Model, Role, Weights
from .provider import ClassifierProvider, Embeddings, Hint, LocalEmbeddings
from .security import sha256


SKILLS = {
    "python": ("python",), "cplusplus": ("c++", "cpp"), "csharp": ("c#", "c sharp"), "rust": ("rust",), "go": ("golang", "go language"),
    "java": ("java",), "javascript": ("javascript",), "typescript": ("typescript",), "sql": ("sql",), "postgresql": ("postgresql", "postgres"),
    "mysql": ("mysql",), "pytorch": ("pytorch",), "tensorflow": ("tensorflow",), "jax": ("jax",), "scikit-learn": ("scikit-learn", "sklearn"),
    "numpy": ("numpy",), "pandas": ("pandas",), "cuda": ("cuda",), "linux": ("linux",), "kubernetes": ("kubernetes", "k8s"),
    "docker": ("docker",), "aws": ("aws", "amazon web services"), "azure": ("microsoft azure", "azure"), "gcp": ("gcp", "google cloud"),
    "spark": ("apache spark", "pyspark", "spark"), "kafka": ("apache kafka", "kafka"), "react": ("react.js", "react"),
    "distributed-systems": ("distributed systems",), "machine-learning": ("machine learning",), "statistics": ("statistics", "statistical modeling"),
    "optimization": ("mathematical optimization", "numerical optimization", "optimization"), "signal-processing": ("signal processing",),
    "computer-vision": ("computer vision",), "nlp": ("natural language processing", "nlp"), "hpc": ("high performance computing", "hpc"),
    "terraform": ("terraform",), "matlab": ("matlab",), "verilog": ("verilog",), "bash": ("bash",), "grpc": ("grpc",),
}
RELATED = {frozenset(pair) for pair in [("tensorflow", "pytorch"), ("tensorflow", "jax"), ("pytorch", "jax"), ("rust", "cplusplus"),
           ("postgresql", "mysql"), ("aws", "azure"), ("azure", "gcp"), ("aws", "gcp"), ("javascript", "typescript"), ("docker", "kubernetes")]}
HIERARCHY = {"sql": {"postgresql", "mysql"}, "machine-learning": {"pytorch", "tensorflow", "jax", "scikit-learn"}, "hpc": {"cuda"}}
SKILL_PATTERN = re.compile(r"(?<![\w+])(?:" + "|".join(re.escape(x) for x in sorted((s for values in SKILLS.values() for s in values), key=len, reverse=True)) + r")(?![\w+#-]|\.[\w])", re.I)
SKILL_KEYS = {alias: key for key, aliases in SKILLS.items() for alias in (key, *aliases)}
DEGREE = r"ph\.?d\.?|doctorate|doctoral degree|master(?:['’]s)?(?: degree)?|m\.?sc\.?|bachelor(?:['’]s)?(?: degree)?|b\.?sc\.?|b\.?tech\.?|associate degree"
DEGREE_RANK = {"associate": 0, "bachelor": 1, "master": 2, "doctorate": 3}
YEARS = r"(?P<years>\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten)\s*(?:\+\s*|(?:–|-|to)\s*\d{1,2}\s*)?years?\b"
NUMBERS = {word: i for i, word in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())}
HEADINGS = re.compile(r"\b(?P<heading>minimum qualifications|required qualifications|requirements|must[- ]haves|essential qualifications|preferred qualifications|desired qualifications|nice to have|responsibilities|research interests)\s*[:\n]", re.I)
HARD = re.compile(r"\b(?:require[sd]?|must|minimum|mandatory|at least|essential|need to|prerequisite)\b", re.I)
SOFT = re.compile(r"\b(?:preferred|desired|desirable|bonus|nice to have|advantage|a plus|helpful|optional|beneficial)\b", re.I)
DISCLAIMER = re.compile(r"\b(?:no experience required|not required|no degree required|degree is not required|(?:do|does|did) not require|or equivalent experience)\b", re.I)
SEPARATORS = re.compile(r"\n|;|(?<=[.!?])\s+(?=[A-Z])")
EMPLOYMENT = r"full[- ]time|part[- ]time|internship|contract|apprenticeship|temporary"
DOCUMENT = re.compile(r"\b(?:curriculum vitae|cover letter|academic transcript|transcripts?|writing sample|research statement|portfolio|r[eé]sum[eé]|cv|references)\b", re.I)


class Outcome(StrEnum):
    SATISFIED = "SATISFIED"
    NOT_SATISFIED = "NOT_SATISFIED"
    UNKNOWN = "UNKNOWN"


class Criterion(Model):
    category: str
    value: FactValue
    priority: Literal["hard", "soft", "information"]
    text: str
    start: int
    end: int
    confidence: float = 1
    uncertainty: str = ""
    comparison: Literal["exact", "minimum", "after", "before", "by", "since", "range", "any"] = "exact"


class JobAnalysis(Model):
    employer: str
    role: str
    source: str
    source_sha256: str
    criteria: tuple[Criterion, ...]
    advisory: tuple[dict[str, str], ...] = ()


class Decision(Model):
    requirement: Criterion
    outcome: Outcome
    fact_ids: tuple[UUID, ...] = ()
    explanation: str
    credit: float = 0


class Fit(Model):
    eligibility: Outcome
    compatibility: float | None
    requirements: tuple[Decision, ...]
    supporting_facts: tuple[UUID, ...]
    relevant_projects: tuple[UUID, ...]
    recommended_role: Role | None
    recommended_resume: UUID | None
    missing_information: tuple[str, ...]
    review: str


def parse_degree(text: str) -> str | None:
    value = re.sub(r"[^a-z]", "", text.casefold())
    if value.startswith(("phd", "doctor")):
        return "doctorate"
    if value.startswith(("master", "msc", "mtech")) or value == "ms":
        return "master"
    if value.startswith(("bachelor", "bsc", "btech")) or value == "bs":
        return "bachelor"
    if value.startswith("associate"):
        return "associate"
    return None


def _number(text: str) -> int:
    return int(text) if text.isdecimal() else NUMBERS[text.casefold()]


def _segments(text: str):
    context = "information"
    ends = [(match.start(), match.end(), match["heading"]) for match in HEADINGS.finditer(text)]
    cursor = 0
    for index, end, heading in [*ends, (len(text), len(text), "")]:
        start = cursor
        for cut in [*SEPARATORS.finditer(text, cursor, index), None]:
            boundary = cut.start() if cut else index
            raw = text[start:boundary]
            phrase = raw.strip(" \t\r•-*")
            if phrase:
                pos = start + raw.index(phrase)
                yield phrase, pos, context
            start = cut.end() if cut else boundary
        label = heading.casefold()
        context = "soft" if SOFT.search(label) else "hard" if label not in {"responsibilities", "research interests", ""} else label or "information"
        cursor = end


def extract(job: Job, provider: ClassifierProvider | None = None) -> JobAnalysis:
    text = plain_html(job.description) if "<" in job.description and re.search(r"</?[a-z][^>]*>", job.description, re.I) else job.description
    text = text[:30_000]
    criteria: list[Criterion] = []
    advisory: list[dict[str, str]] = []
    seen: set[tuple] = set()
    for phrase, pos, context in _segments(text):
        if INSTRUCTION.search(phrase):
            continue
        starts_hard = bool(HARD.search(phrase))
        priority = "soft" if SOFT.search(phrase) and not starts_hard else "hard" if starts_hard else context if context in {"hard", "soft"} else "information"
        if DISCLAIMER.search(phrase) and "or equivalent experience" not in phrase.casefold():
            priority = "information"
        before = len(criteria)

        def add(category: str, value: FactValue, force=None, uncertainty="", comparison="exact") -> None:
            level = force or priority
            key = (category, value, level, comparison)
            if key not in seen:
                seen.add(key)
                criteria.append(Criterion(category=category, value=value, priority=level, text=phrase, start=pos, end=pos + len(phrase),
                                           confidence=0.65 if uncertainty else 1, uncertainty=uncertainty, comparison=comparison))

        if context in {"responsibilities", "research interests"} and priority == "information":
            add("responsibility" if context == "responsibilities" else "research", phrase, "soft")
        degree = re.search(r"\b(?:" + DEGREE + r")(?!\w)", phrase, re.I)
        if degree:
            alternatives = {parse_degree(match[0]) for match in re.finditer(r"\b(?:" + DEGREE + r")(?!\w)", phrase, re.I)}
            level = parse_degree(degree[0])
            if level:
                if len(alternatives) > 1 and re.search(r"\bor\b|/", phrase):
                    level = min((item for item in alternatives if item), key=DEGREE_RANK.__getitem__)
                uncertain = "Degree equivalency, completion, or field must be reviewed" if re.search(r"\b(?:equivalent|enrolled|pursuing)\b|\bdegree in\b|\b(?:bachelor|master|phd)\s+in\b", phrase, re.I) else ""
                add("degree", level, uncertainty=uncertain, comparison="minimum")
        years = re.search(YEARS, phrase, re.I)
        if years and re.search(r"experience|worked|professional|industry|research", phrase, re.I):
            tail = phrase[years.end():].casefold().strip()
            discipline = re.search(r"^of (.{1,80}) experience\b", tail)
            focused = re.search(r"years?\s+(?:of\s+)?(?:professional\s+)?experience\s+(?:with|in|using)\b", phrase, re.I) or (
                discipline is not None and discipline[1] not in {"relevant", "professional", "industry", "work", "relevant professional"})
            add("experience", _number(years["years"]), uncertainty="Experience in a particular discipline needs evidence" if focused else "", comparison="minimum")
        if re.search(r"graduat|class of", phrase, re.I):
            dates = tuple(re.findall(r"\b(?:19|20)\d{2}\b", phrase))
            if dates:
                constraint = re.search(r"\b(after|before|by|since)\s+(?:19|20)\d{2}\b", phrase, re.I)
                ranged = bool(re.search(r"\b(?:between|through|to)\b|\d\s*[–-]\s*\d", phrase, re.I))
                operator = constraint[1].casefold() if len(dates) == 1 and constraint else "range" if len(dates) == 2 and ranged else "any"
                add("graduation_year", dates, uncertainty="Year boundary needs interpretation" if len(dates) > 2 else "", comparison=operator)
        duration = re.search(r"\b(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)[ -]+months?\b", phrase, re.I)
        if duration and re.search(r"intern|contract|availability|available|commit", phrase, re.I):
            timing = re.search(r"\b(?:exact(?:ly)?|fixed|calendar dates)\b", phrase, re.I)
            add("duration_months", _number(duration[1]), comparison="minimum",
                uncertainty="An exact duration or calendar commitment requires review" if timing else "")
        employment = re.search(r"\b(" + EMPLOYMENT + r")\b", phrase, re.I)
        if employment:
            term = re.sub(r"\s+", "-", employment[1].casefold())
            add("employment_type", term, "information" if duration and term == "internship" or DOCUMENT.search(phrase) else None)
        location = re.search(r"\b(?:location\s*[:–-]|based in|onsite in|on-site in|work in|located in|reside in)\s+([A-Z][\w .'-]{1,45}?)(?=\s+\b(?:is|and|with|at least|required|preferred|must|only)\b|[,.(]|$)", phrase, re.I)
        if location and not re.search(r"(?:authorized to|right to)\s*$", phrase[:location.start()], re.I):
            ambiguous = re.search(r"\bor\b", location[1], re.I)
            add("location", location[1].strip().strip(".").casefold(), uncertainty="Candidate location alternatives need review" if ambiguous else "")
        mode = re.search(r"\b(remote|hybrid|on[- ]?site)\b", phrase, re.I)
        if mode:
            add("work_mode", mode[1].casefold().replace("on-site", "onsite").replace("on site", "onsite"),
                uncertainty="Multiple work modes mentioned" if len(re.findall(r"\b(?:remote|hybrid|on[- ]?site)\b", phrase, re.I)) > 1 else "")
        auth = re.search(r"\b(?:authorized to work|work authorization|right to work|no visa sponsorship|without sponsorship|sponsorship unavailable)\b", phrase, re.I)
        if auth:
            country = re.search(r"\b(?:in|for)\s+(?:the\s+)?(U\.?S\.?A?|United States|UK|United Kingdom|Canada|India|Germany|Australia)(?!\w)", phrase, re.I)
            normalized = country[1].casefold().replace(".", "") if country else ""
            normalized = {"us": "united states", "usa": "united states", "uk": "united kingdom"}.get(normalized, normalized)
            no_sponsor = bool(re.search(r"\b(?:without sponsorship|no visa sponsorship|sponsorship unavailable)\b", phrase, re.I))
            add("work_authorization", (normalized, "no-sponsorship" if no_sponsor else "authorized"),
                uncertainty="Jurisdiction absent" if not normalized else "")
        if re.search(r"deadline|apply by|applications close", phrase, re.I):
            add("deadline", phrase, "information")
        if re.search(r"[$€£₹]|\b(?:salary|compensation|stipend|pay range)\b", phrase, re.I):
            add("compensation", phrase, "information")
        if re.search(r"\b(?:submit|attach|upload|include|provide|required|application requires)\b", phrase, re.I):
            for document in DOCUMENT.finditer(phrase):
                add("document", document[0].casefold())
        if priority in {"hard", "soft"}:
            skills = tuple(dict.fromkeys(SKILL_KEYS[match[0].casefold()] for match in SKILL_PATTERN.finditer(phrase)))
            if len(skills) > 1 and re.search(r"\bor\b", phrase, re.I):
                uncertain = "Mixed alternatives need review" if re.search(r"\band\b", phrase, re.I) else ""
                add("skill_any", skills, uncertainty=uncertain, comparison="any")
            else:
                for skill in skills:
                    add("skill", skill, uncertainty="An alternative qualification needs review" if re.search(r"\bor\b", phrase, re.I) else "")
        if len(criteria) == before and priority == "hard" and 3 <= len(phrase.split()) <= 45:
            add("unclassified", phrase, uncertainty="Explicit constraint needs owner interpretation")
            label = phrase.rstrip(".!?").strip()
            if provider and re.fullmatch(r"[a-zA-Z -]{5,120}", label):
                identity = sha256(phrase.encode())[:24]
                hint = Hint(field_id=identity, label=label, kind="job-requirement", choices=())
                proposal = provider.classify(hint)
                if (proposal and proposal.field_id == identity and proposal.confidence >= 0.95 and not proposal.human_review_required
                        and proposal.semantic_category in {"education", "experience", "location", "skill", "availability"}
                        and not proposal.proposed_answer and not proposal.candidate_fact_refs and not proposal.contextual_constraints):
                    advisory.append({"source_text": phrase, "suggested_category": proposal.semantic_category})
    return JobAnalysis(employer=job.employer, role=job.role, source=job.url, source_sha256=sha256(text.encode()), criteria=tuple(criteria), advisory=tuple(advisory))


ROLE_PATTERNS = {
    Role.QUANT_RESEARCH: r"quant(?:itative)? (?:research|analyst)", Role.QUANT_DEV: r"quant(?:itative)? (?:dev|engineer)",
    Role.RESEARCH_INTERNSHIP: r"(?:research.*intern|intern.*research)", Role.ML_RESEARCH: r"(?:machine learning|ml|ai) (?:research|scientist)",
    Role.ML_ENGINEERING: r"(?:machine learning|ml) (?:engineer|developer)", Role.AI_ENGINEERING: r"(?:generative ai|ai|llm) (?:engineer|developer)",
    Role.SYSTEMS: r"(?:systems?|infrastructure|kernel|site reliability|embedded) (?:engineer|developer)|\bsre\b",
    Role.SOFTWARE: r"(?:software|backend|front[- ]?end|full[- ]?stack) (?:engineer|developer)",
}


def role_for(job: Job) -> Role | None:
    return job.category or next((role for role, pattern in ROLE_PATTERNS.items() if re.search(pattern, job.role, re.I)), None)


def verified(profile: CandidateProfile) -> dict[str, Fact]:
    return {key: item for key, item in profile.general_facts().items() if item.sensitivity != "sensitive"}


def _skills(profile: CandidateProfile, facts: dict[str, Fact]) -> dict[str, set[UUID]]:
    result: dict[str, set[UUID]] = defaultdict(set)
    for key, fact in facts.items():
        if key not in {"skills", "language", "framework", "algorithm"} and not key.endswith(".skills") and not key.startswith(("language.", "framework.", "algorithm.")):
            continue
        values = fact.value if isinstance(fact.value, tuple) else (fact.value,)
        for value in values:
            if isinstance(value, str) and value.casefold() in SKILL_KEYS:
                result[SKILL_KEYS[value.casefold()]].add(fact.id)
    for edge in profile.links:
        if edge.relation == "uses-skill" and edge.source in {fact.id for fact in facts.values()}:
            for ids in result.values():
                if edge.target in ids:
                    ids.add(edge.source)
    return result


def _decision(item: Criterion, facts: dict[str, Fact], skills: dict[str, set[UUID]], profile: CandidateProfile, embeddings: Embeddings) -> Decision:
    def result(outcome: Outcome, reason: str, refs=(), credit=0.0) -> Decision:
        return Decision(requirement=item, outcome=outcome, explanation=reason, fact_ids=tuple(sorted(set(refs))), credit=credit)

    if item.uncertainty:
        return result(Outcome.UNKNOWN, item.uncertainty)
    name, value = item.category, item.value
    if name in {"skill", "skill_any"}:
        expected = value if isinstance(value, tuple) else (str(value),)
        exact = {ref for key in expected for ref in skills.get(key, ())}
        related = {ref for key in expected for actual in skills if frozenset((key, actual)) in RELATED or actual in HIERARCHY.get(key, ()) for ref in skills[actual]}
        if exact:
            return result(Outcome.SATISFIED, "Verified exact skill or alias", exact, 1)
        return result(Outcome.UNKNOWN, "Related skill evidence" if related else "No verified exact skill evidence", related,
                      0.25 if related and item.priority == "soft" else 0)
    if name in {"responsibility", "research"}:
        candidates = [(embeddings.similarity(str(fact.value), item.text), fact.id) for fact in facts.values()
                      if fact.key.startswith(("project.", "research.", "employment.", "career."))]
        score, identity = max(candidates, default=(0.0, None))
        if identity and math.isfinite(score) and score > 0:
            return result(Outcome.UNKNOWN, "Semantic relevance to verified candidate evidence", (identity,), min(score, 1.0))
        return result(Outcome.UNKNOWN, "No supported semantic alignment")
    if name == "degree":
        ranks = [(DEGREE_RANK[degree], fact.id) for fact in facts.values() if re.fullmatch(r"education(?:\.\d+)?\.degree", fact.key)
                 and isinstance(fact.value, str) and (degree := parse_degree(fact.value))]
        if ranks:
            rank, identity = max(ranks)
            degree_met = rank >= DEGREE_RANK.get(str(value), 99)
            return result(Outcome.SATISFIED if degree_met else Outcome.NOT_SATISFIED, "Compared verified degree level", (identity,), float(degree_met))
    if name == "graduation_year" and isinstance(value, tuple) and 1 <= len(value) <= 2:
        fact = facts.get("education.graduation_year") or facts.get("education.graduation")
        if fact and re.fullmatch(r"\d{4}(?:-\d{2}-\d{2})?", str(fact.value)):
            year = str(fact.value)[:4]
            matched = {"range": min(value) <= year <= max(value), "after": year > value[0], "before": year < value[0],
                       "by": year <= value[0], "since": year >= value[0]}.get(item.comparison, year in value)
            return result(Outcome.SATISFIED if matched else Outcome.NOT_SATISFIED, "Compared verified graduation year", (fact.id,), float(matched))
    if name == "work_authorization" and isinstance(value, tuple) and len(value) == 2:
        key = "work_authorization." + value[0].replace(" ", "-")
        if value[1] == "no-sponsorship":
            key += ".without-sponsorship"
        actual = profile.general_facts().get(key)
        if actual and type(actual.value) is bool:
            return result(Outcome.SATISFIED if actual.value else Outcome.NOT_SATISFIED, "Compared an explicit owner-verified authorization fact", (actual.id,), float(actual.value))
    key_by_category = {"experience": "experience.years", "duration_months": "availability.duration_months", "location": "availability.location",
                       "work_mode": "availability.work_mode", "employment_type": "availability.employment_type"}
    fact = facts.get(key_by_category.get(name, ""))
    if fact:
        satisfied: bool | None = None
        if name in {"experience", "duration_months"} and type(fact.value) in {int, float} and type(value) in {int, float}:
            satisfied = float(str(fact.value)) >= float(str(value))
        elif isinstance(value, str) and isinstance(fact.value, (str, tuple)):
            offered = (fact.value,) if isinstance(fact.value, str) else fact.value
            satisfied = value.casefold().replace("on-site", "onsite") in {part.casefold().replace("on-site", "onsite") for part in offered}
        if satisfied is not None:
            return result(Outcome.SATISFIED if satisfied else Outcome.NOT_SATISFIED, "Compared explicitly verified candidate evidence", (fact.id,), float(satisfied))
    if name == "document" and value in {"résumé", "resume", "cv", "curriculum vitae"} and profile.resumes:
        return result(Outcome.SATISFIED, "Registered résumé available for owner selection", credit=1)
    return result(Outcome.UNKNOWN, "Verified evidence or owner interpretation required")


def evaluate(job: Job, analysis: JobAnalysis, profile: CandidateProfile, *, weights: Weights | None = None,
             embeddings: Embeddings | None = None) -> Fit:
    facts = verified(profile)
    skills = _skills(profile, facts)
    backend = embeddings or LocalEmbeddings()
    decisions = tuple(_decision(item, facts, skills, profile, backend) for item in analysis.criteria if item.priority != "information")
    hard = [decision.outcome for decision in decisions if decision.requirement.priority == "hard"]
    eligibility = Outcome.NOT_SATISFIED if Outcome.NOT_SATISFIED in hard else Outcome.UNKNOWN if not hard or Outcome.UNKNOWN in hard else Outcome.SATISFIED
    slots: dict[str, list[float]] = defaultdict(list)
    for item in decisions:
        category = item.requirement.category
        group = {"skill": "skill", "skill_any": "skill", "experience": "experience", "research": "objective", "responsibility": "objective"}.get(
            category, "eligibility" if item.requirement.priority == "hard" else "preference")
        slots[group].append(item.credit)
    configured = (weights or Weights()).model_dump()
    total = sum(configured[key] for key in slots)
    score = round(100 * sum(configured[key] * sum(values) / len(values) for key, values in slots.items()) / total, 2) if total else None
    related = {ref for result in decisions for ref in result.fact_ids}
    projects = tuple(fact.id for fact in facts.values() if fact.id in related and fact.key.startswith(("project.", "research.")))
    role = role_for(job)
    selected = next((resume.id for resume in profile.resumes if role in resume.roles), None)
    return Fit(eligibility=eligibility, compatibility=score, requirements=decisions, supporting_facts=tuple(sorted(related)), relevant_projects=projects,
               recommended_role=role, recommended_resume=selected, missing_information=tuple(dict.fromkeys(x.requirement.text for x in decisions if x.outcome == Outcome.UNKNOWN)),
               review={Outcome.UNKNOWN: "Review unresolved eligibility and role fit", Outcome.NOT_SATISFIED: "Review explicit eligibility mismatch",
                       Outcome.SATISFIED: "Review role fit and approval before any transfer"}[eligibility])
