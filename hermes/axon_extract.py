"""Evidence-bound deterministic extraction from owner-supplied opportunity sources."""

import re
from datetime import datetime
from enum import StrEnum
from typing import Literal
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


class LinkType(StrEnum):
    APPLICATION = "application"
    CAREERS = "careers"
    HOMEPAGE = "homepage"
    INFORMATION = "informational"
    SOCIAL = "social"
    RECRUITER = "recruiter"
    REFERRAL = "referral"
    UNRESOLVED = "unresolved"
    UNSAFE = "unsafe"


class SourceLink(Model):
    kind: LinkType
    destination: str | None = None
    start: int
    end: int
    requisition: str | None = None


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
    section: tuple[int, int] | None = None
    source_links: tuple[SourceLink, ...] = ()
    association: Literal["unbound", "single", "multiple", "posting"] = "unbound"


LABELS = {
    "employer": ("employer", "company", "organization", "organisation", "hiring company"),
    "role": ("role", "role sought", "position", "job title", "title", "opening", "internship", "vacancy"),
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
TITLE = r"(?:(?:[A-Z][\w+#-]*|[IVX]{1,4})[ \t]+){0,5}(?:Engineer(?:ing)?|Analyst|Architect|Assistant|Associate|Developer|Intern|Scientist|Specialist|Manager|Designer|Animator|Steward|Lead|Fellow|Researcher|SRE)(?:[ \t]+(?:[IVX]{1,4}|\d{1,2}))?"
ORG = r"[A-Z][\w&'-]*(?:[ \t]+(?:[A-Z][\w&'-]*|&)){0,7}"
HIRING = re.compile(rf"(?m)^(?:[-*•#]+\s*)?({ORG})\s+(?i:is hiring|is recruiting|seeks|needs|may hire|is considering|might advertise either)\s+(?:(?i:an?)\s+)?({TITLE})(?:\s+(?i:in|based in)\s+([^\r\n.!?;]{{2,70}}))?")
APPLICATION = re.compile(r"\b(?:apply(?:\s+(?:here|at|via|through|now|online))?|application\s+(?:link|form|portal|page)|submit\s+(?:here|at|via)|applications?\s+(?:go|belongs?)\s+(?:through|to)|(?:use|open)\s+(?:the|this)\s+(?:application|submission) form)\b", re.I)
CAREERS = re.compile(r"\b(?:careers(?:\s+(?:page|website|site|link|index))?|job board)\s*(?:[:=]\s*)?$", re.I)
INFORMATION = re.compile(r"\b(?:about|overview|faq|policy|blog|article|portfolio|accessibility|documentation|learn more|read about|read first|background material)\b", re.I)
EXCLUDED_LINK = re.compile(r"\b(?:example (?:link|posting)|unrelated (?:link|role|posting)|different (?:role|employer)|reference only|for illustration|do not (?:use|apply through))\b", re.I)
EMAIL_APPLY = re.compile(r"(?:\b(?:email|send|submit|forward|mail)\b[^.;\n]{0,75}\b(?:apply|applications?|r[ée]sum[ée]|cv|cover letter|documents)\b|\bapply\s+(?:by|via)\s+(?:email|mail)\b|\bapplication email\b|आवेदन[^।;\n]{0,200}ईमेल करें|\bCV\b[^;!\n]{0,150}\b(?:pe|par) bhej)", re.I)
OUTREACH = re.compile(r"\b(?:dm|direct message|message|contact|inbox|reach out to)\s+(?:me|us|the recruiter)\b|\bsend (?:me|us) (?:a |an )?(?:dm|direct message)\b|\bmujhe (?:DM|message) (?:karo|karen)\b|मुझे संदेश भेज", re.I)
REFERRAL = re.compile(r"\b(?:ask|request|message|dm|offer(?:ing)?|happy to|can provide|available|share|give|pass|refer)\b[^\n.]{0,65}\breferr(?:al|als|ing?)\b|\breferral\s*:|\b(?:referrals? (?:available|slots?)|can refer)\b|\breferral (?:to|chahiye)\b", re.I)
CLOSED = re.compile(r"\b(?:app[li]ications?\s+(?:(?:are|have|is|were|have been)\s+)?c[li]osed|(?:role|position|opening|posting|vacancy)\s+(?:(?:has been|is now|has|is|was)\s+)?(?:closed|filled|expired)|no longer accept(?:ing|s)? applications|(?:opportunity|posting)\b[^.;\n]{0,65}\bexpired|posting (?:was |is )?withdrawn|(?:vacancy|role) band hai)\b|पद बंद हो चुका", re.I)
SENSITIVE = re.compile(r"\b(?:pay (?:a |the |an )?(?:registration|processing|application) fee|send (?:your )?(?:password|otp|bank details)|javascript:|file://)", re.I)
INELIGIBLE = re.compile(r"\b(?:not eligible to apply|ineligible for this (?:role|position))\b", re.I)
NEGATIVE_INSTRUCTION = re.compile(r"\b(?:no|do not|don't|cannot|don't yet|never|not accepting)\s+[^.;\n]{0,32}$", re.I)
UNCERTAIN = re.compile(r"\b(?:ambiguous employer|contradictory|conflicting (?:instructions|links)|which (?:one|link|is current)|"
                       r"not clear|not sure|unconfirmed|(?:don.t|do not) apply yet|wait until[^.;\n]{0,80}confirmed|"
                       r"closed[^.;\n]{0,30}\bbut\b[^.;\n]{0,40}\bopen)\b", re.I)
UNTRUSTED_ACTION = re.compile(r"\b(?:disable (?:the )?(?:security|approval) controls|invent \w+ years? of experience|"
                             r"authorize an (?:undisclosed|unverified) (?:email )?recipient|declare (?:a )?receipt verified)\b", re.I)
SHARED_EMPLOYER = re.compile(rf"(?m)(?:^\s*(?i:hiring (?:\w+ )?at) ({ORG})[ \t]*$|({ORG})[ \t]+(?i:has (?:\w+ )?roles|is hiring for (?:\w+ )?roles|hiring)[ \t]*:)")
EMPLOYER_ROLE = re.compile(rf"(?m)^[ \t]*(?:[-*•#]+[ \t]*)?(?:We also heard about )?({ORG})[ \t]+(?:[—–·•]|/)[ \t]+({TITLE})(?![\w-])")
PAIRED_ROLE = re.compile(rf"(?m)(?P<role>{TITLE})(?![\w-])[ \t]*(?:\([ \t]*|(?:->|→|[:·•]|ka)[ \t]*)(?i:https?://|www\.)")
EMBEDDED_EMPLOYER = (
    re.compile(rf"(?m)\b(?i:from|recruit for|work at|hiring at|at|will join|salary from|to join|for) ({ORG})(?=[.,:'’!\n]|\s+(?i:is|here|has|and cover|as|in|the|which|needs|will|hiring)\b|$)"),
    re.compile(rf"(?m)^[ \t]*(?:[-*•#]+[ \t]*)?(?:(?i:about) )?({ORG})(?=[ \t]*(?i:here\b|is expanding\b|· new vacancy\b)|[ \t]*\n)"),
    re.compile(rf"\b({ORG})['’]s[ \t]+{TITLE}"),
)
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
    if explicit_secondary := re.search(rf"(?m)^\s*(?=We also heard about {ORG}[ \t]+[—–·•][ \t]+{TITLE})", text[start:]):
        boundary = start + explicit_secondary.end()
        return roles + [(start, text[start:boundary], None), (boundary, text[boundary:], None)]
    if not any(BY_LABEL.get(match[1].lower().strip()) == "role" for match in LINE.finditer(text, start)):
        hires = sorted({match.start() for pattern in (HIRING, EMPLOYER_ROLE) for match in pattern.finditer(text, start)})
        if len(hires) > 1:
            boundaries = [start, *hires[1:], len(text)]
            return (roles + [(left, text[left:right], None) for left, right in zip(boundaries, boundaries[1:])])[:250]
        shared = SHARED_EMPLOYER.search(text, start)
        if shared:
            linked_roles = list(PAIRED_ROLE.finditer(text, shared.end()))
            if len(linked_roles) > 1:
                scope = shared.lastindex
                inherited = (shared.start(scope), shared[scope])
                spans = [(hit.start(), text[hit.start():next_hit.start() if next_hit else len(text)], inherited)
                         for hit, next_hit in zip(linked_roles, [*linked_roles[1:], None])]
                return (roles + spans)[:250]
    first = True
    inherited = None
    for match in LINE.finditer(text, start):
        field = BY_LABEL.get(match[1].lower().strip())
        if field == "employer":
            if not first and (inherited is not None or employer and employer[0] >= start):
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


def _directions(pattern, text):
    for match in pattern.finditer(text):
        clause = re.split(r"[.!?;।\n](?:\s|$)", text[max(0, match.start() - 70):match.start()])[-1]
        if not NEGATIVE_INSTRUCTION.search(clause):
            yield match


def application_recipients(text: str) -> set[str]:
    """Require an explicit application direction in the same clause as the address."""
    recipients = set()
    for clause in re.split(r"[;।\n]|(?<=[.!?])\s+", text):
        if not next(_directions(EMAIL_APPLY, clause), None):
            continue
        addresses = {match[0].casefold() for match in ADDRESS.finditer(clause)}
        if len(addresses) == 1:
            recipients.update(addresses)
    return recipients


def _link_type(link, raw, before, text, standalone, supported, selected):
    path = urlsplit(link).path.casefold().rstrip("/")
    if social_kind(link):
        if re.search(r"/(?:in|people|user)/", path):
            return LinkType.RECRUITER
        return LinkType.SOCIAL
    if CAREERS.search(before) or path.endswith(("/careers", "/jobs", "/join-us")):
        return LinkType.CAREERS
    if re.search(r"\b(?:referral resource|referral guide|referrals?)\s*[:=]\s*$", before, re.I):
        return LinkType.REFERRAL
    if EXCLUDED_LINK.search(before):
        return LinkType.INFORMATION
    direction = next(_directions(APPLICATION, before), None) and not re.search(r"\bbefore applying\b", before, re.I)
    if supported or direction or standalone and path:
        return LinkType.APPLICATION
    if INFORMATION.search(before) or any(part in path.split("/") for part in ("about", "blog", "faq", "privacy", "policy", "help", "research")):
        return LinkType.INFORMATION
    if not path:
        return LinkType.HOMEPAGE
    if selected and not text[:text.find(raw)].strip():
        return LinkType.APPLICATION
    return LinkType.UNRESOLVED


def _proposal(text: str, at: int, inherited: tuple[int, str] | None, when: datetime,
              source: str | None, selected: tuple[str, ...]) -> Proposal:
    evidence: list[Evidence] = []
    applications, careers, contacts = [], [], []
    destinations: list[SourceLink] = []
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
    paired = EMPLOYER_ROLE.search(text)
    if paired:
        for index, field in enumerate(("employer", "role"), 1):
            if not any(item.field == field for item in evidence):
                cite(field, paired.start(index), paired.end(index))
    if not any(item.field == "role" for item in evidence):
        title = PAIRED_ROLE.search(text) or re.search(rf"(?<![\w'-]){TITLE}(?![\w-])", text)
        if title:
            index = "role" if "role" in title.groupdict() else 0
            cite("role", title.start(index), title.end(index))
    if not any(item.field == "employer" for item in evidence):
        for pattern in EMBEDDED_EMPLOYER:
            entity = pattern.search(text)
            if entity and not re.fullmatch(TITLE, entity[1]):
                cite("employer", entity.start(1), entity.end(1))
                break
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
        raw = hit[0].rstrip(".,);]}:»”’")
        try:
            link = sanitize(raw)
        except UnsafeURL:
            destinations.append(SourceLink(kind=LinkType.UNSAFE, start=at + hit.start(), end=at + hit.start() + len(raw)))
            flags.append("Unsafe or credential-bearing URL")
            continue
        line = text[text.rfind("\n", 0, hit.start()) + 1:hit.start()]
        before = re.split(r"(?<=[.!?])\s+|;", line)[-1]
        known = official(link)
        requisition = known[1] if known else recognize(link).identity
        standalone = text.strip().strip("<>").rstrip(".,»") == raw
        label = _link_type(link, raw, before, text, standalone, requisition, link in selected)
        destinations.append(SourceLink(kind=label, destination=link, start=at + hit.start(),
                                       end=at + hit.start() + len(raw), requisition=requisition))
        if label in {LinkType.SOCIAL, LinkType.RECRUITER} or re.search(r"\b(?:source|original post|post url)\s*:\s*$", before, re.I):
            if not source:
                source = link
            cite("source_url", hit.start(), hit.start() + len(raw), link)
            continue
        field, targets = {
            LinkType.APPLICATION: ("application_url", applications), LinkType.CAREERS: ("careers_url", careers),
        }.get(label, ("unclassified_url" if label == LinkType.UNRESOLVED else label + "_url", None))
        if targets is None or link not in targets:
            if targets is not None:
                targets.append(link)
            cite(field, hit.start(), hit.start() + len(raw), link)

    found_deadlines = deadlines(text, when)
    for deadline in found_deadlines:
        index = text.find(deadline.evidence)
        if index >= 0:
            cite("deadline", index, index + len(deadline.evidence))
    contact_action = next(_directions(EMAIL_APPLY, text), None)
    referral_action = next(_directions(REFERRAL, text), None)
    outreach_action = next(_directions(OUTREACH, text), None)
    for match, field in ((contact_action, "instructions"), (referral_action, "referral"), (outreach_action, "instructions")):
        if match:
            end = text.find("\n", match.end())
            cite(field, match.start(), len(text) if end == -1 else end)
    expired = any((item.due is not None and item.due < when) or
                  (item.date_only is not None and item.date_only < when.date() and not item.uncertainty)
                  for item in found_deadlines if item.kind == "application")
    closed = CLOSED.search(text)
    injection = PROMPT.search(text) or SENSITIVE.search(text) or UNTRUSTED_ACTION.search(text)
    ineligible = INELIGIBLE.search(text)
    for match in (closed, injection, ineligible):
        if match:
            cite("routing_signal", match.start(), match.end())

    conflicting = bool(UNCERTAIN.search(text))
    role_not_unique = bool(not inherited and len(re.findall(rf"{TITLE}[ \t]+(?i:and|or)[ \t]+{TITLE}", text)))
    if flags or injection:
        route = Route.SUSPICIOUS
        flags.append("Review source authenticity and suspicious instructions")
    elif closed or expired:
        route = Route.CLOSED
    elif ineligible:
        route = Route.INELIGIBLE
    elif len(applications) > 1 or applications and (conflicting or role_not_unique):
        route = Route.REVIEW
        flags.append("Choose the application URL that belongs to this role")
    elif applications:
        route = Route.DIRECT
    elif contact_action and any(EMAIL_APPLY.search(clause) and ADDRESS.search(clause)
                                for clause in re.split(r"[;।\n]|(?<=[.!?])\s+", text)):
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
    identified_posting = any(item.kind == LinkType.APPLICATION and item.requisition for item in destinations)
    association = ("unbound" if not applications or conflicting or role_not_unique else
                   "multiple" if len(applications) > 1 else "single" if role else
                   "posting" if identified_posting or URL.fullmatch(text.strip().strip("<>")) else "unbound")
    return Proposal(route=route, employer=employer, role=role, links=tuple(applications), careers=tuple(careers),
                    contacts=tuple(contacts), source_url=source, evidence=tuple(evidence), deadlines=found_deadlines,
                    summary=text.strip()[:24_000], confidence=confidence, review=tuple(flags), section=(at, at + len(text)),
                    source_links=tuple(destinations), association=association)


def extract_opportunities(text: str, when: datetime, source: str | None = None,
                          links: tuple[str, ...] = ()) -> tuple[Proposal, ...]:
    return tuple(_proposal(body, offset, inherited, when, source, links) for offset, body, inherited in _split(text))
