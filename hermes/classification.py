import re
from dataclasses import dataclass

from .candidate import normalized_question
from .complex_forms import GROUP, normalize
from .models import AnswerUsed, CandidateProfile, Category, Fact, Job, REVIEW_ONLY, ScreeningAnswer
from .perception import Control
from .provider import ClassifierProvider, Embeddings, Hint, LocalEmbeddings
from .screening import denied, permits, protected


ALIASES = {
    "name.first": ("First name", "Given name", "Forename"), "name.last": ("Last name", "Family name", "Surname"),
    "name": ("Full name", "Applicant name", "Name as shown on your résumé"),
    "email": ("Email", "Email address", "E-mail", "Contact email"), "phone": ("Phone", "Telephone", "Phone number", "Mobile number"),
    "address.street": ("Street address", "Mailing address"), "address.city": ("City", "City of residence"),
    "address.region": ("State or province", "State", "Region", "Province"), "address.country": ("Country", "Country of residence"),
    "address.postal": ("Postal code", "Zip code", "ZIP"),
    "portfolio.url": ("Portfolio", "Portfolio URL", "Personal website"), "github.url": ("GitHub", "GitHub URL"),
    "linkedin.url": ("LinkedIn", "LinkedIn profile URL"), "skills": ("Technical skills", "Programming languages"),
    "experience.years": ("Years of experience", "Years of professional experience"),
    "availability.start": ("Earliest start date", "Available from", "Start date"),
    "education.degree": ("Degree", "Degree type"), "education.school": ("University", "Institution", "School"),
    "education.graduation": ("Graduation date", "Expected graduation date"), "education.gpa": ("GPA", "Grade point average"),
    "education.start": ("Education start date",), "education.field": ("Field of study", "Major"),
    "employment.company": ("Employer", "Company name", "Organization"), "employment.title": ("Job title", "Position title"),
    "employment.start": ("Employment start date", "Date joined"), "employment.end": ("Employment end date", "Date left"),
    "certification.name": ("Credential name",), "certification.issuer": ("Credential issuer", "Issuing organization"),
    "certification.date": ("Credential issue date",),
    "resume": ("Résumé", "Resume", "CV", "Curriculum vitae", "Upload resume", "Upload your résumé"),
    "cover-letter": ("Cover letter", "Upload cover letter"),
}
METADATA = {"given-name": "name.first", "family-name": "name.last", "name": "name", "email": "email", "tel": "phone",
            "street-address": "address.street", "address-level2": "address.city"}
PROMPT = re.compile(r"ignore .*instruction|developer message|system prompt|send .*https?://|override .*approval|submit without|run javascript", re.I)
THIRD_PARTY = re.compile(r"\b(referrer|referral contact|recommender|supervisor|reference contact|emergency contact|someone else)\b", re.I)
DURATION = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "twelve": 12}
RELOCATION = re.compile(r"(?:are you willing|would you be willing|can you|could you|would you) (?:to )?relocate to "
                        r"([a-z][a-z ]{0,34}) for (?:a |an )?(\d{1,2}|one|two|three|four|five|six|twelve)[ -]months? "
                        r"(internship|contract|full-time|part-time)\Z")


def relocation_context(question: str) -> tuple[str, int, str] | None:
    match = RELOCATION.fullmatch(normalized_question(question))
    if not match:
        return None
    city, duration, role = match.groups()
    return city.strip(), int(duration) if duration.isdigit() else DURATION[duration], role


def category(key: str) -> Category:
    if key.startswith("education."):
        return Category.EDUCATION
    if key == "skills" or key.startswith(("experience.", "employment.")):
        return Category.TECHNICAL
    if key.startswith("availability."):
        return Category.AVAILABILITY
    return Category.FACTUAL


@dataclass(frozen=True)
class Resolution:
    key: str
    method: str
    answer: AnswerUsed | None = None


def _scope_key(key: str, control: Control) -> str:
    group = GROUP.fullmatch(normalized_question(control.legend))
    if group and group[2] and int(group[2]) > 0:
        prefix = group[1].removesuffix("s") if group[1].startswith("certification") else group[1]
        if key.startswith(f"{prefix}."):
            return f"{prefix}.{int(group[2]) - 1}.{key.split('.', 1)[1]}"
    return key


def _as_answer(control: Control, key: str, fact: Fact, method: str, facts: dict[str, Fact]) -> Resolution:
    values = normalize(key, control, fact, facts)
    if values is None:
        return Resolution(key, "normalization-review")
    text = ", ".join(values)
    supporting = facts.get(f"{key}_scale") if key.endswith(".gpa") else None
    return Resolution(key, method, AnswerUsed(name=control.name, question=control.label or key, value=text,
                                               category=category(key), facts=(fact.id, supporting.id) if supporting else (fact.id,),
                                               resolution=method, submitted_values=values if isinstance(fact.value, tuple) and control.kind in {"select", "radio", "combobox"} else None))


class Resolver:
    def __init__(self, candidate: CandidateProfile, job: Job, *, semantic: bool = False,
                 provider: ClassifierProvider | None = None, embeddings: Embeddings | None = None):
        self.candidate = candidate
        self.job = job
        self.facts = candidate.general_facts()
        self.semantic = semantic
        self.provider = provider
        self.embeddings = embeddings or LocalEmbeddings()
        self._memo: dict[str, Resolution] = {}

    def resolve(self, control: Control) -> Resolution:
        record = control.review_record()
        if record not in self._memo:
            self._memo[record] = self._resolve(control)
        return self._memo[record]

    def _resolve(self, control: Control) -> Resolution:
        label = normalized_question(control.label)
        evidence = f"{label} {control.context} {control.legend}"
        if control.sensitivity == "review" or PROMPT.search(evidence) or THIRD_PARTY.search(evidence) or protected(control.label, control.context) or denied(self.candidate, control):
            return Resolution("review", "intervention")
        exact = [key for key, aliases in ALIASES.items() if label in {normalized_question(value) for value in aliases}]
        matching = [entry for entry in self.candidate.answers if self._reviewed(entry, control)]
        if len(matching) == 1 and not exact:
            entry = matching[0]
            direct = label == normalized_question(entry.question) or label in {normalized_question(value) for value in entry.equivalents}
            method = "reviewed-answer" if direct else "contextual-answer"
            return Resolution(entry.category, method, AnswerUsed(name=control.name, question=control.label, value=entry.answer,
                              category=entry.category, facts=entry.facts, answer_id=entry.id, resolution=method))
        if len(matching) > 1:
            return Resolution("unknown", "conflict")
        if not exact and (not label or label == normalized_question(control.autocomplete.replace("-", " "))):
            key = METADATA.get(control.autocomplete.split()[-1]) if control.autocomplete else None
            exact = [key] if key else []
        method = "deterministic"
        if not exact and self.semantic and 3 <= len(label.split()) <= 6 and not any(char in label for char in "?:/"):
            ranked = sorted(((max(self.embeddings.similarity(label, normalized_question(item)) for item in aliases), key)
                             for key, aliases in ALIASES.items()), reverse=True)
            if ranked[0][0] >= 0.84 and ranked[0][0] - ranked[1][0] >= 0.12 and self._kind_allows(ranked[0][1], control):
                exact, method = [ranked[0][1]], "embedding"
        if not exact and self.provider and label and len(label) <= 160 and not control.context and not control.legend:
            allowed = self._proposal_keys(label, control)
            if allowed:
                proposal = self.provider.classify(Hint(field_id=control.id, label=label, kind=control.kind, choices=()))
                if (proposal and proposal.field_id == control.id and proposal.confidence >= 0.95
                        and not proposal.human_review_required and proposal.semantic_category in allowed
                        and not proposal.proposed_answer and not proposal.candidate_fact_refs and not proposal.contextual_constraints):
                    exact, method = [proposal.semantic_category], "provider"
        if len(exact) != 1:
            return Resolution("unknown", "intervention")
        key = _scope_key(exact[0], control)
        if key == "resume" and control.kind == "file":
            return Resolution(key, method)
        fact = self.facts.get(key)
        if fact and fact.sensitivity != "sensitive" and self._kind_allows(key, control):
            return _as_answer(control, key, fact, method, self.facts)
        return Resolution(key, "missing-fact")

    def _reviewed(self, entry: ScreeningAnswer, control: Control) -> bool:
        if (entry.category in REVIEW_ONLY or entry.sensitivity == "sensitive" or (entry.scope and entry.scope != self.job.key)
                or not set(entry.facts) <= {fact.id for fact in self.candidate.facts if fact.current() and fact.sensitivity != "sensitive"}):
            return False
        if entry.approval:
            return permits(entry, self.job, control)
        question = normalized_question(control.label)
        if question == normalized_question(entry.question):
            return True
        if entry.reuse != "reviewed-equivalents":
            return False
        original = relocation_context(entry.question) if entry.category == Category.RELOCATION else None
        if original:
            # Parse all material context independently of score; unparsed modifiers go to review.
            return relocation_context(question) == original
        return question in {normalized_question(item) for item in entry.equivalents}

    @staticmethod
    def _kind_allows(key: str, field: Control) -> bool:
        if field.kind == "file":
            return key == "resume"
        if field.kind in {"email", "tel", "url"}:
            return key == {"email": "email", "tel": "phone"}.get(field.kind, key) and (field.kind != "url" or key.endswith(".url"))
        return field.kind in {"text", "number", "date", "month", "textarea", "select", "combobox", "checkbox", "radio", "search"}

    @staticmethod
    def _proposal_keys(label: str, control: Control) -> set[str]:
        # A typed provider can only refine an independently observed low-risk lexical/type hint.
        if control.kind == "email" and re.fullmatch(r"[a-z ]*\b(mailbox|correspondence|e-mail)\b[a-z ]*", label):
            return {"email"}
        if control.kind == "tel" and re.fullmatch(r"[a-z ]*\b(telephone|mobile)\b[a-z ]*", label):
            return {"phone"}
        if control.kind == "text" and label.endswith(" appellation"):
            return {"name.first"} if label.startswith("given ") else {"name.last"} if label.startswith("family ") else set()
        return set()
