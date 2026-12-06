from datetime import datetime, timezone
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, FiniteFloat, model_validator


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class Platform(StrEnum):
    GREENHOUSE = "greenhouse"
    LEVER = "lever"
    ASHBY = "ashby"


class Mode(StrEnum):
    COPILOT = "COPILOT"
    SUPERVISED = "SUPERVISED"
    AUTONOMOUS = "AUTONOMOUS"


class Role(StrEnum):
    QUANT_RESEARCH = "quantitative-research"
    QUANT_DEV = "quantitative-development"
    ML_RESEARCH = "machine-learning-research"
    ML_ENGINEERING = "machine-learning-engineering"
    AI_ENGINEERING = "ai-engineering"
    SOFTWARE = "software-engineering"
    SYSTEMS = "systems-engineering"
    RESEARCH_INTERNSHIP = "research-internship"


class Category(StrEnum):
    FACTUAL = "factual"
    TECHNICAL = "technical"
    EDUCATION = "education"
    AVAILABILITY = "availability"
    RELOCATION = "relocation"
    COMPENSATION = "compensation"
    WORK_AUTHORIZATION = "work-authorization"
    LEGAL = "legal"
    DEMOGRAPHIC = "demographic"
    COMPANY = "company"
    MOTIVATION = "motivation"
    UNKNOWN = "unknown"


REVIEW_ONLY = {Category.LEGAL, Category.DEMOGRAPHIC, Category.UNKNOWN}
FactValue = str | bool | int | FiniteFloat | tuple[str, ...]


class DocumentEvidence(Model):
    document: str = Field(min_length=1, max_length=260)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    line: int = Field(ge=1)
    excerpt: str = Field(min_length=1, max_length=1800)
    json_pointer: str | None = None


class Fact(Model):
    id: UUID = Field(default_factory=uuid4)
    key: str = Field(pattern=r"^[a-z][a-z0-9_.-]{0,79}$")
    value: FactValue
    source: str = Field(min_length=1, max_length=300)
    verified: bool = False
    verified_at: AwareDatetime | None = None
    sensitivity: Literal["personal", "sensitive", "public"] = "personal"
    context: str = Field(default="general", min_length=1, max_length=150)
    expires_at: AwareDatetime | None = None
    evidence: DocumentEvidence | None = None

    @model_validator(mode="after")
    def check_verification(self) -> "Fact":
        if self.verified != (self.verified_at is not None):
            raise ValueError("Verification and its timestamp must agree")
        if self.verified_at and self.verified_at > utcnow():
            raise ValueError("Verification must have occurred already")
        return self

    def current(self) -> bool:
        return self.verified and (self.expires_at is None or self.expires_at > utcnow())


class ScreeningScope(Model):
    mode: Literal["once", "equivalent", "employer", "role", "context", "never"]
    job: str
    employer: str
    role: Role | None
    intent: str
    location: str = ""
    duration_months: int | None = None
    employment_type: str = ""
    compensation: str = ""
    field_context: str = ""
    expires_at: AwareDatetime | None = None


class ScreeningAnswer(Model):
    id: UUID = Field(default_factory=uuid4)
    question: str = Field(min_length=1, max_length=1000)
    equivalents: tuple[str, ...] = ()
    answer: str = Field(min_length=1, max_length=4000)
    facts: tuple[UUID, ...] = Field(min_length=1)
    category: Category
    sensitivity: Literal["personal", "sensitive", "public"] = "personal"
    context: str = Field(min_length=1, max_length=150)
    scope: str | None = None
    confidence: Literal[1] = 1
    verified_at: AwareDatetime
    reuse: Literal["exact", "reviewed-equivalents"] = "exact"
    approval: ScreeningScope | None = None


class Resume(Model):
    id: UUID
    label: str = Field(min_length=1, max_length=120)
    roles: tuple[Role, ...] = Field(min_length=1)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class EvidenceLink(Model):
    source: UUID
    relation: Literal["uses-skill", "produced", "supported-by", "demonstrates", "part-of"]
    target: UUID


class CandidateProfile(Model):
    revision: int = Field(default=0, ge=0)
    synthetic: bool = False
    facts: tuple[Fact, ...] = ()
    answers: tuple[ScreeningAnswer, ...] = ()
    resumes: tuple[Resume, ...] = ()
    links: tuple[EvidenceLink, ...] = ()
    screening_denials: tuple[ScreeningScope, ...] = ()

    @model_validator(mode="after")
    def check_references(self) -> "CandidateProfile":
        facts = {fact.id: fact for fact in self.facts}
        if len(facts) != len(self.facts):
            raise ValueError("Fact IDs must be unique")
        if any(link.source == link.target or link.source not in facts or link.target not in facts for link in self.links):
            raise ValueError("Evidence links require two distinct profile fact IDs")
        current = [(fact.key, fact.context) for fact in self.facts if fact.current()]
        if len(set(current)) != len(current):
            raise ValueError("Conflicting or duplicate verified facts require review")
        if any(answer.verified_at > utcnow() or not set(answer.facts) <= facts.keys() for answer in self.answers):
            raise ValueError("Screening answers require a past verification and valid fact references")
        if len({answer.id for answer in self.answers}) != len(self.answers):
            raise ValueError("Screening answer IDs must be unique")
        if len({resume.id for resume in self.resumes}) != len(self.resumes):
            raise ValueError("Résumé IDs must be unique")
        roles = [role for resume in self.resumes for role in resume.roles]
        if len(set(roles)) != len(roles):
            raise ValueError("Select one approved résumé per role in each profile revision")
        return self

    def general_facts(self) -> dict[str, Fact]:
        return {fact.key: fact for fact in self.facts if fact.current() and fact.context == "general"}


class Availability(StrEnum):
    ACTIVE = "active"
    CLOSED = "closed"
    INACCESSIBLE = "inaccessible"
    AUTHENTICATION = "authentication-required"
    TEMPORARY = "temporarily-unavailable"
    UNKNOWN = "unknown"


class Requirement(Model):
    key: str
    expected: FactValue
    operation: Literal["includes", "equals", "at-least"] = "equals"
    group: Literal["skill", "eligibility", "objective", "experience", "preference"]
    required: bool = False


class Job(Model):
    platform: Platform | Literal["tenant-static"]
    key: str
    url: str
    employer: str
    role: str
    category: Role | None = None
    description: str = ""
    availability: Availability
    requirements: tuple[Requirement, ...] = ()
    apply_url: str | None = None


class Match(Model):
    score: float
    matched: tuple[str, ...]
    missing: tuple[str, ...]
    uncertain: tuple[str, ...]
    hard_failures: tuple[str, ...]
    hard_unknown: tuple[str, ...]
    fact_ids: tuple[UUID, ...]


class Weights(Model):
    skill: float = Field(default=35, ge=0, allow_inf_nan=False)
    eligibility: float = Field(default=25, ge=0, allow_inf_nan=False)
    objective: float = Field(default=20, ge=0, allow_inf_nan=False)
    experience: float = Field(default=10, ge=0, allow_inf_nan=False)
    preference: float = Field(default=10, ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def check_sum(self) -> "Weights":
        if sum(self.model_dump().values()) <= 0:
            raise ValueError("At least one compatibility weight must be positive")
        return self


class State(StrEnum):
    QUEUED = "QUEUED"
    VALIDATING_URL = "VALIDATING_URL"
    PLATFORM_DETECTED = "PLATFORM_DETECTED"
    JOB_EXTRACTED = "JOB_EXTRACTED"
    ELIGIBILITY_CHECKED = "ELIGIBILITY_CHECKED"
    PROFILE_MATCHED = "PROFILE_MATCHED"
    APPLICATION_PREPARED = "APPLICATION_PREPARED"
    AUTHENTICATION_REQUIRED = "AUTHENTICATION_REQUIRED"
    FORM_DISCOVERED = "FORM_DISCOVERED"
    FORM_IN_PROGRESS = "FORM_IN_PROGRESS"
    HUMAN_INPUT_REQUIRED = "HUMAN_INPUT_REQUIRED"
    FORM_COMPLETED = "FORM_COMPLETED"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    READY_TO_SUBMIT = "READY_TO_SUBMIT"
    SUBMISSION_IN_PROGRESS = "SUBMISSION_IN_PROGRESS"
    SUBMITTED_UNVERIFIED = "SUBMITTED_UNVERIFIED"
    SUBMISSION_VERIFIED = "SUBMISSION_VERIFIED"
    SUBMISSION_AMBIGUOUS = "SUBMISSION_AMBIGUOUS"
    CLOSED = "CLOSED"
    INELIGIBLE = "INELIGIBLE"
    BLOCKED = "BLOCKED"
    UNSUPPORTED = "UNSUPPORTED"
    FAILED_RETRYABLE = "FAILED_RETRYABLE"
    FAILED_TERMINAL = "FAILED_TERMINAL"
    CANCELLED = "CANCELLED"


class StandingGrant(Model):
    batch: UUID
    domains: frozenset[str] = Field(min_length=1)
    roles: frozenset[Role] = Field(min_length=1)
    minimum_score: float = Field(ge=0, le=100, allow_inf_nan=False)
    resumes: frozenset[UUID] = Field(min_length=1)
    categories: frozenset[Category] = Field(min_length=1)
    max_count: int = Field(ge=1, le=100)
    expires_at: AwareDatetime
    allow_submit: Literal[True]


Text = Annotated[str, Field(min_length=1, max_length=300)]


class AnswerUsed(Model):
    name: Text
    question: str
    value: str
    submitted_value: str | None = None
    submitted_values: tuple[str, ...] | None = None
    resolution: str = "deterministic"
    category: Category
    facts: tuple[UUID, ...]
    answer_id: UUID | None = None


class Prepared(Model):
    job_key: str
    profile_revision: int
    resume: Resume
    fields: tuple[str, ...]
    answers: tuple[AnswerUsed, ...]
    submission_scope: "SubmissionScope | None" = None


class SubmissionScope(Model):
    employer: str
    job_key: str
    job_url: str
    form_url: str
    destination: str
    submission_scope: Literal["mock-application"] = "mock-application"
    declarations: tuple[str, ...] = ()
    session_required: bool = False
