"""Evidence-bound deterministic extraction from owner-supplied opportunity sources."""

import re
from datetime import datetime
from enum import StrEnum
from urllib.parse import urlsplit
from uuid import uuid4

from pydantic import ConfigDict, Field

from .classification import PROMPT
from .mail_intelligence import Deadline, deadlines
from .models import Model
from .portal_catalog import recognize
from .resolver import official, sanitize
from .security import UnsafeURL


class Kind(StrEnum):
    TEXT = "text"
    EMAIL = "email"
    LINKEDIN = "linkedin"
    X = "x"
    CLIPBOARD = "clipboard"
    CAPTURE = "capture"
    MARKDOWN = "markdown"
    DOCUMENT = "document"
    SCREENSHOT = "screenshot"


class Route(StrEnum):
    DIRECT = "DIRECT_APPLICATION"
    EMAIL = "EMAIL_APPLICATION"
    OUTREACH = "RECRUITER_OUTREACH"
    REFERRAL = "REFERRAL_REQUEST"
    DISCOVERY = "ALTERNATIVE_DISCOVERY"
    HANDOFF = "MANUAL_PLATFORM_HANDOFF"
    REVIEW = "OWNER_REVIEW"
    CLOSED = "CLOSED"
    INELIGIBLE = "INELIGIBLE"
    UNSUPPORTED = "UNSUPPORTED"
    SUSPICIOUS = "SUSPICIOUS"


class Evidence(Model):
    model_config = ConfigDict(str_strip_whitespace=False)
    field: str
    value: str
    quote: str
    start: int
    end: int


class Proposal(Model):
    id: str = Field(default_factory=lambda: str(uuid4()))
    route: Route
    employer: str = ""
    role: str = ""
    links: tuple[str, ...] = ()
    careers: tuple[str, ...] = ()
    contacts: tuple[str, ...] = ()
    source_url: str | None = None
    evidence: tuple[Evidence, ...] = ()
    deadlines: tuple[Deadline, ...] = ()
    summary: str = ""
    confidence: str
    review: tuple[str, ...] = ()


LABELS = {
    "employer": ("employer", "company", "organization", "organisation", "hiring company"),
    "role": ("role", "position", "job title", "title", "opening"),
    "location": ("location", "based in", "office", "workplace"),
    "employment": ("employment type", "employment", "job type", "type"),
    "duration": ("duration", "internship duration"),
    "eligibility": ("eligibility", "qualifications", "requirements", "who can apply"),
    "graduation": ("graduation year", "graduation years", "graduating class", "batch"),
    "skills": ("skills", "required skills", "tech stack"),
    "recruiter": ("recruiter", "hiring contact", "hiring manager", "posted by"),
    "instructions": ("instructions", "application instructions", "how to apply", "subject"),
    "documents": ("required documents", "documents", "attachments"),
    "referral": ("referral", "referral instructions"),
    "compensation": ("compensation", "salary", "stipend", "pay"),
}
BY_LABEL = {label: field for field, labels in LABELS.items() for label in labels}
LINE = re.compile(r"(?m)^[ \t]*(?:[-*>#]+[ \t]*)?(?:\*\*)?([A-Za-z -]{2,45})(?:\*\*)?[ \t]*:(?:\*\*)?[ \t]*([^\r\n]+)")
URL = re.compile(r"""(?i)\b(?:https?://|www\.)[^\s<>"']+""")
ADDRESS = re.compile(r"(?i)(?<![\w.+-])[A-Z0-9][A-Z0-9._%+-]{0,63}@[A-Z0-9](?:[A-Z0-9.-]{0,200})\.[A-Z]{2,24}\b")
HIRING = re.compile(r"(?m)^([^\r\n.!?]{2,100}?)\s+(?i:is hiring|seeks)\s+(?:(?i:an?)\s+)?([^\r\n.!?]{2,120}?)(?:\s+(?i:in|based in)\s+([^\r\n.!?]{2,70}))?(?=[.!?\r\n]|\Z)")
APPLICATION = re.compile(r"\b(?:apply(?:\s+(?:here|at|via|through|now|online))?|application\s+(?:link|form|portal)|submit\s+(?:here|at|via))\b", re.I)
CAREERS = re.compile(r"\b(?:careers(?:\s+(?:page|website|site|link))?|job board)\s*[:=]\s*$", re.I)
EMAIL_APPLY = re.compile(r"(?:\b(?:email|send|submit|forward)\b.{0,75}\b(?:apply|applications?|r[ée]sum[ée]|cv|cover letter|documents)\b|\bapply\s+(?:by|via)\s+(?:email|mail)\b|\bapplication email\b)", re.I)
OUTREACH = re.compile(r"\b(?:dm|direct message|message|contact|reach out to)\s+(?:me|us|the recruiter)\b", re.I)
REFERRAL = re.compile(r"\b(?:ask|request|message|dm|offer(?:ing)?|happy to|can provide|available|share)\b[^\n.]{0,65}\breferr(?:al|als|ing?)\b|\breferral\s*:", re.I)
CLOSED = re.compile(r"\b(?:applications?\s+(?:are\s+|have\s+)?closed|(?:role|position|opening|posting)\s+(?:(?:has|is|was)\s+)?(?:closed|filled|expired)|no longer accepting applications)\b", re.I)
SENSITIVE = re.compile(r"\b(?:pay (?:a |the |an )?(?:registration|processing|application) fee|send (?:your )?(?:password|otp|bank details)|javascript:|file://)", re.I)
INELIGIBLE = re.compile(r"\b(?:not eligible to apply|ineligible for this (?:role|position))\b", re.I)
SUPPLEMENT = {
    "employment": re.compile(r"\b(?:full[- ]time|part[- ]time|contract|apprenticeship|permanent|internship)\b", re.I),
    "duration": re.compile(r"\b(?:\d{1,2}|three|six|twelve)[- ](?:weeks?|months?)\b", re.I),
    "graduation": re.compile(r"\b(?:graduat(?:e|es|ion|ing)|class of|batch of)\s*(?:in |year )?(?:20\d{2})(?:(?:\s*(?:to|[-–/,])\s*)20\d{2})?\b", re.I),
    "documents": re.compile(r"\b(?:submit|attach|include|send)\b[^\n.]{0,110}\b(?:résumé|resume|CV|cover letter|portfolio|transcript)\b", re.I),
}


def social_kind(url: str) -> Kind | None:
    host = urlsplit(url).hostname or ""
    for domain, kind in (("linkedin.com", Kind.LINKEDIN), ("lnkd.in", Kind.LINKEDIN),
                         ("x.com", Kind.X), ("twitter.com", Kind.X), ("t.co", Kind.X)):
        if host == domain or host.endswith("." + domain):
            return kind
    return None


def _split(text: str) -> list[tuple[int, str, tuple[int, str] | None]]:
    lines = list(re.finditer(r"[^\r\n]+", text))
    if lines and all(URL.fullmatch(line[0].strip().strip("<>")) for line in lines):
        return [(line.start(), line[0], None) for line in lines[:250]]
    roles, employer = [], None
    start = 0
    for line in lines:
        if URL.fullmatch(line[0].strip().strip("<>")):
            roles.append((line.start(), line[0], None))
            start = line.end()
        else:
            break
    if not any(BY_LABEL.get(match[1].lower().strip()) == "role" for match in LINE.finditer(text, start)):
        hires = list(HIRING.finditer(text, start))
        if len(hires) > 1:
            boundaries = [start, *(match.start() for match in hires[1:]), len(text)]
            return (roles + [(left, text[left:right], None) for left, right in zip(boundaries, boundaries[1:])])[:250]
    first = True
    inherited = None
    for match in LINE.finditer(text, start):
        field = BY_LABEL.get(match[1].lower().strip())
        if field == "employer":
            if not first:
                roles.append((start, text[start:match.start()], inherited))
                start = match.start()
                first = True
                inherited = None
            employer = (match.start(2), match[2].strip())
        elif field == "role":
            if not first:
                roles.append((start, text[start:match.start()], inherited))
                start = match.start()
                inherited = employer
            first = False
    roles.append((start, text[start:], inherited))
    return roles[:250]


def _proposal(text: str, at: int, inherited: tuple[int, str] | None, when: datetime,
              source: str | None, selected: tuple[str, ...]) -> Proposal:
    evidence: list[Evidence] = []
    applications, careers, contacts, other = [], [], [], []
    flags = []

    def cite(field: str, start: int, end: int, value: str | None = None) -> None:
        quote = text[start:end]
        cleaned = (quote if value is None else value).strip()
        if cleaned:
            evidence.append(Evidence(field=field, value=cleaned[:1000], quote=quote[:1000],
                                     start=at + start, end=at + min(end, start + 1000)))

    if inherited:
        index, employer_name = inherited
        evidence.append(Evidence(field="employer", value=employer_name, quote=employer_name,
                                 start=index, end=index + len(employer_name)))
    for hit in LINE.finditer(text):
        field = BY_LABEL.get(hit[1].lower().strip())
        if field:
            cite(field, hit.start(2), hit.end(2), hit[2].strip().strip("*"))
    lead = HIRING.search(text)
    if lead:
        for index, field in enumerate(("employer", "role", "location"), 1):
            if lead[index] and not any(item.field == field for item in evidence):
                cite(field, lead.start(index), lead.end(index))
    for field, pattern in SUPPLEMENT.items():
        if not any(item.field == field for item in evidence):
            for hit in list(pattern.finditer(text))[:8]:
                cite(field, hit.start(), hit.end())
    urls = list(URL.finditer(text))[:60]
    for hit in list(ADDRESS.finditer(text))[:32]:
        header = text[text.rfind("\n", 0, hit.start()) + 1:hit.start()]
        if re.match(r"\s*(from|to|cc|bcc|reply-to|delivered-to)\s*:", header, re.I):
            continue
        address = hit[0].casefold()
        if address not in contacts and not any(link.start() <= hit.start() < link.end() for link in urls):
            contacts.append(address)
            cite("contact", hit.start(), hit.end(), address)

    for hit in urls:
        raw = hit[0].rstrip(".,);]}:")
        try:
            link = sanitize(raw)
        except UnsafeURL:
            flags.append("Unsafe or credential-bearing URL")
            continue
        line = text[text.rfind("\n", 0, hit.start()) + 1:hit.start()]
        if social_kind(link) or re.search(r"\b(?:source|original post|post url)\s*:\s*$", line, re.I):
            if not source:
                source = link
            cite("source_url", hit.start(), hit.start() + len(raw), link)
            continue
        portal = recognize(link)
        if CAREERS.search(line):
            field, targets = "careers_url", careers
        elif APPLICATION.search(line) or official(link) or portal.identity or text.strip().strip("<>").rstrip(".,") == raw or link in selected:
            field, targets = "application_url", applications
        else:
            field, targets = "unclassified_url", other
        if link not in targets:
            targets.append(link)
            cite(field, hit.start(), hit.start() + len(raw), link)

    found_deadlines = deadlines(text, when)
    for deadline in found_deadlines:
        index = text.find(deadline.evidence)
        if index >= 0:
            cite("deadline", index, index + len(deadline.evidence))
    contact_action = EMAIL_APPLY.search(text)
    referral_action = REFERRAL.search(text)
    outreach_action = OUTREACH.search(text)
    for match, field in ((contact_action, "instructions"), (referral_action, "referral"), (outreach_action, "instructions")):
        if match:
            end = text.find("\n", match.end())
            cite(field, match.start(), len(text) if end == -1 else end)
    expired = any((item.due is not None and item.due < when) or
                  (item.date_only is not None and item.date_only < when.date() and not item.uncertainty)
                  for item in found_deadlines if item.kind == "application")
    closed = CLOSED.search(text)
    injection = PROMPT.search(text) or SENSITIVE.search(text)
    ineligible = INELIGIBLE.search(text)
    for match in (closed, injection, ineligible):
        if match:
            cite("routing_signal", match.start(), match.end())

    if flags or injection:
        route = Route.SUSPICIOUS
        flags.append("Review source authenticity and suspicious instructions")
    elif closed or expired:
        route = Route.CLOSED
    elif ineligible:
        route = Route.INELIGIBLE
    elif len(applications) > 1:
        route = Route.REVIEW
        flags.append("Choose the application URL that belongs to this role")
    elif applications:
        route = Route.DIRECT
    elif contact_action and contacts:
        route = Route.EMAIL
        flags.append("Verify the recipient and exact instructions before preparing an email")
    elif referral_action:
        route = Route.REFERRAL
    elif outreach_action:
        route = Route.OUTREACH
    elif careers:
        route = Route.DISCOVERY
    elif source and social_kind(source) and (URL.fullmatch(text.strip()) or not text.strip()):
        route = Route.HANDOFF
        flags.append("Capture the visible post content to extract the opportunity")
    elif evidence or text.strip():
        route = Route.REVIEW
        flags.append("Confirm the role, employer and application route")
    else:
        route = Route.UNSUPPORTED
        flags.append("Provide text or a manual transcription")
    employer = next((item.value for item in evidence if item.field == "employer"), "")
    role = next((item.value for item in evidence if item.field == "role"), "")
    confidence = "review" if flags else "supported" if employer and role or applications else "limited"
    return Proposal(route=route, employer=employer, role=role, links=tuple(applications), careers=tuple(careers),
                    contacts=tuple(contacts), source_url=source, evidence=tuple(evidence), deadlines=found_deadlines,
                    summary=text.strip()[:24_000], confidence=confidence, review=tuple(flags))


def extract_opportunities(text: str, when: datetime, source: str | None = None,
                          links: tuple[str, ...] = ()) -> tuple[Proposal, ...]:
    return tuple(_proposal(body, offset, inherited, when, source, links) for offset, body, inherited in _split(text))
