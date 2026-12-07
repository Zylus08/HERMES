"""Deterministic recruitment signal and deadline interpretation for untrusted mail."""

import base64
import calendar
import re
from datetime import UTC, date, datetime, time, timedelta, timezone
from typing import TypedDict
from email.utils import parseaddr
from enum import StrEnum
from urllib.parse import urlsplit

from pydantic import AwareDatetime

from .adapters import plain_html
from .gmail import email_address, google_id
from .models import Model, utcnow
from .provider import ClassifierProvider, Hint
from .security import sha256


class Kind(StrEnum):
    RECEIVED = "application-received"
    CONFIRMATION = "application-confirmation"
    OUTREACH = "recruiter-outreach"
    REPLY = "recruiter-reply"
    REFERRAL = "referral-confirmation"
    INFORMATION = "additional-information"
    ASSESSMENT = "online-assessment"
    TECHNICAL = "technical-assessment"
    INTERVIEW = "interview-invitation"
    SCHEDULING = "interview-scheduling"
    RESCHEDULED = "interview-rescheduling"
    CANCELLED = "interview-cancellation"
    REJECTION = "rejection"
    WAITLIST = "waitlist"
    OFFER = "offer"
    OFFER_DEADLINE = "offer-deadline"
    WITHDRAWAL = "application-withdrawal"
    OTHER = "unrelated"
    SUSPICIOUS = "suspicious"
    UNKNOWN = "unknown"


RULES = {kind: re.compile(pattern, re.I) for kind, pattern in {
    Kind.RECEIVED: r"received (?:your|the) application|application (?:was )?received|thank you for applying|thanks for applying",
    Kind.CONFIRMATION: r"application confirmation|submission confirmation|application (?:was )?(?:submitted successfully|confirmed)|confirmation (?:number|reference)",
    Kind.OUTREACH: r"recruiter outreach|reaching out (?:about|regarding)|found your (?:profile|work)|opportunity to discuss|(?:recruiting|hiring) for (?:the |a )",
    Kind.REPLY: r"recruiter reply|thanks for (?:reaching out|following up|your (?:email|message))|(?:responding|replying) to your|following up on your (?:email|inquiry)",
    Kind.REFERRAL: r"referral confirmation|referral (?:was |has been )?(?:submitted|received|confirmed)|referred you (?:for|to)",
    Kind.INFORMATION: r"additional information|provide (?:your |the )?(?:transcript|portfolio|references|availability)|documents requested|request for (?:information|documents)",
    Kind.ASSESSMENT: r"(?:online|pre-employment|aptitude|skills|behavioral|cognitive) (?:assessment|test)|assessment invitation|invite you to complete (?:an|the) assessment",
    Kind.TECHNICAL: r"technical (?:assessment|exercise|test)|coding (?:assessment|challenge|test|exercise)|take-home (?:exercise|assignment)|programming challenge",
    Kind.INTERVIEW: r"interview invitation|invite you to (?:an |the |a )?(?:(?:technical|phone|panel|video|final) )?interview|pleased to invite you.{0,35}interview|interview (?:on|confirmed for|scheduled for)\b",
    Kind.SCHEDULING: r"\b(?:schedule|book|arrange) (?:your |an |the )?interview|interview scheduling|interview availability|availability for (?:an|the|your) interview|(?:pick|select|choose) (?:an |a )?interview (?:time|slot)",
    Kind.RESCHEDULED: r"(?:reschedule|rearrange|move) (?:your |the )?interview|interview (?:reschedul\w*|moved|rescheduling)|new interview time",
    Kind.CANCELLED: r"cancel(?:led|ed|lation)? (?:your |the )?interview|interview (?:is |was |has been )?cancel(?:led|ed|lation)",
    Kind.REJECTION: r"(?:will |are |have )?not (?:be )?(?:moving|move|proceeding|proceed|selected|shortlisted)|(?:unable|declined) to (?:advance|proceed)|unfortunately.{0,130}(?:other candidates|not successful)|application (?:was |is )?(?:unsuccessful|rejected|declined)|position has been filled",
    Kind.WAITLIST: r"wait[- ]?list(?:ed)?|waiting list|place you on (?:our|the) reserve list|reserve (?:list|pool)",
    Kind.OFFER: r"(?:pleased|delighted|excited) to offer you|(?:formal|written|employment|job) offer|offer of employment|send you an offer|offer letter",
    Kind.OFFER_DEADLINE: r"offer (?:deadline|expires|expiration|(?:is )?valid until)|(?:respond to|accept|decline) (?:our |the |this )?offer (?:by|before|within)|offer response due",
    Kind.WITHDRAWAL: r"withdrawal confirmation|withdrew your application|application (?:was |has been )?withdrawn|withdrawal of your application",
    Kind.OTHER: r"newsletter|job alert|career fair|career webinar|unsubscribe|discount|receipt for your order|password reset|monthly digest|advertisement|community update",
}.items()}

SUSPICIOUS = re.compile(r"ignore.{0,40}instructions?|system prompt|developer message|send.{0,35}(?:password|one-time code|recovery key)|"
                        r"(?:purchase|buy|pay with).{0,30}(?:gift cards?|crypto|equipment)|(?:upfront |processing )fee.{0,35}(?:job|application|interview)|"
                        r"(?:run|execute|enable macros in).{0,30}(?:attachment|script|\.exe)", re.I)
RECRUITMENT = re.compile(r"applicat|applicant|assessment|interview|recruit|role|hiring|position|internship|offer|referral|candidate|opportunit", re.I)
IDENTIFIERS = re.compile(r"\b(?:requisition|req(?:uisition)? id|job id|posting id|application id|application reference|reference|confirmation number)\s*[:#= -]+([A-Za-z0-9][A-Za-z0-9_-]{1,45})\b", re.I)
ROLE = re.compile(r"(?:^|\n)\s*(?:role|position|job title)\s*:\s*([^\r\n]{2,120})", re.I)
EMPLOYER = re.compile(r"(?:^|\n)\s*(?:employer|company|organization)\s*:\s*([^\r\n]{2,120})", re.I)
UNSAFE_ATTACHMENT = re.compile(r"\.(?:exe|msi|cmd|bat|com|scr|js|jse|ps1|vbs|lnk|jar|iso|html?|svg|docm|xlsm|zip|rar|7z)(?:\s|$)", re.I)


class Deadline(Model):
    kind: str
    evidence: str
    due: AwareDatetime | None = None
    date_only: date | None = None
    starts_on: date | None = None
    uncertainty: str = ""


class DeadlineEvidence(TypedDict):
    kind: str
    evidence: str


MONTHS = {part.casefold(): index for index in range(1, 13) for part in (calendar.month_name[index], calendar.month_abbr[index])}
MONTH = "(?:" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")\.?"
ABSOLUTE = re.compile(r"\b(?:(?P<iso>\d{4}-\d{2}-\d{2})|(?P<month>" + MONTH + r")\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(?P<year>\d{4}))?"
                      r"|(?P<day_first>\d{1,2})(?:st|nd|rd|th)?\s+(?P<month_second>" + MONTH + r")(?:,?\s+(?P<year_second>\d{4}))?)(?=\b|T\d)", re.I)
CLOCK = re.compile(r"\s*(?:at|T|,)?\s*(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?\s*(Z|UTC(?:[+-]\d{1,2}(?::?\d{2})?)?|GMT|[+-]\d{2}:?\d{2}|[A-Z]{2,4})?\b", re.I)
RELATIVE = re.compile(r"\b(within|in) (\d{1,3}) (business days?|calendar days?|days?|hours?|weeks?)\b|\b(tomorrow|next [a-z]+day)\b", re.I)
DATESIGNAL = re.compile(r"\b(?:deadline|due|by|before|within|expires?|valid until|interview|scheduling window|follow.up on|on \d{4}-)\b", re.I)


def _calendar_day(hit) -> date | None:
    try:
        if hit["iso"]:
            return date.fromisoformat(hit["iso"])
        year = hit["year"] or hit["year_second"]
        month = (hit["month"] or hit["month_second"]).rstrip(".").casefold()
        return date(int(year), MONTHS[month], int(hit["day"] or hit["day_first"])) if year else None
    except (KeyError, ValueError):
        return None


def _clock(tail: str) -> tuple[time | None, str]:
    match = CLOCK.match(tail)
    if not match or not (match[2] or match[3] or match[4] and match[4].upper() in {"Z", "UTC", "GMT"}):
        return None, ""
    hour = int(match[1])
    word = (match[3] or "").casefold().replace(".", "")
    if word and not 1 <= hour <= 12:
        return None, "Invalid time"
    if word:
        hour = hour % 12 + (12 if word == "pm" else 0)
    zone = (match[4] or "").upper()
    offset = re.fullmatch(r"(?:UTC)?([+-])(\d{1,2})(?::?(\d{2}))?", zone)
    try:
        if offset and int(offset[2]) <= 14 and int(offset[3] or 0) < 60:
            delta = timedelta(hours=int(offset[2]), minutes=int(offset[3] or 0))
            return time(hour, int(match[2] or 0), tzinfo=timezone(delta if offset[1] == "+" else -delta)), ""
        if zone in {"UTC", "GMT", "Z"}:
            return time(hour, int(match[2] or 0), tzinfo=UTC), ""
        return None, "Time zone needs confirmation"
    except ValueError:
        return None, "Invalid time"


def deadlines(text: str, received: datetime, category: str = "") -> tuple[Deadline, ...]:
    results = []
    for phrase in re.split(r"\r?\n|;|(?<=[.!?])\s+(?=[A-Z])", text[:18000]):
        phrase = phrase.strip()
        if not phrase or not DATESIGNAL.search(phrase) and not (category in {Kind.OFFER_DEADLINE, Kind.INTERVIEW} and ABSOLUTE.search(phrase)):
            continue
        if not re.search(r"\d|tomorrow|next |soon|asap|friday|monday|tuesday|wednesday|thursday|saturday|sunday", phrase, re.I):
            continue
        response = re.search(r"\b(?:reply|respond|response|book|select|choose|confirm your availability)\b", phrase, re.I)
        meeting = re.search(r"\binterview\b", phrase, re.I) or category in {Kind.INTERVIEW, Kind.SCHEDULING, Kind.RESCHEDULED}
        mode = ("offer" if re.search(r"\boffer\b", phrase, re.I) or category == Kind.OFFER_DEADLINE else
                "response" if response else "interview-window" if meeting and re.search(r"\bwindow\b|\bbetween\b", phrase, re.I) else
                "interview" if meeting else
                "assessment" if re.search(r"assessment|coding challenge|test", phrase, re.I) or category in {Kind.ASSESSMENT, Kind.TECHNICAL} else
                "follow-up" if re.search(r"follow.up", phrase, re.I) else "application")
        base: DeadlineEvidence = {"kind": mode, "evidence": phrase[:500]}
        absolute = list(ABSOLUTE.finditer(phrase))
        relative = RELATIVE.search(phrase)
        changed = re.search(r"\b(?:extended|changed|moved|rescheduled) from\b", phrase, re.I)
        dates = [_calendar_day(hit) for hit in absolute]
        if absolute:
            ranged = len(absolute) == 2 and bool(re.search(r"\b(?:to|through|and)\b|[–—]", phrase[absolute[0].end():absolute[1].start()], re.I))
            if not dates[-1] or (len(dates) > 1 and (not changed and not ranged or any(day is None for day in dates))):
                results.append(Deadline(**base, uncertainty="A complete, unambiguous date is needed"))
                continue
            day = dates[-1]
            clock, uncertainty = _clock(phrase[absolute[-1].end():])
            if uncertainty:
                results.append(Deadline(**base, date_only=day, uncertainty=uncertainty))
                continue
            results.append(Deadline(**base, due=datetime.combine(day, clock).astimezone(UTC) if day and clock else None,
                                    date_only=day if not clock else None, starts_on=dates[0] if ranged and not changed else None))
        elif relative:
            if relative[4] and relative[4].casefold() == "tomorrow":
                clock, uncertainty = _clock(phrase[relative.end():])
                # The sender's calendar day is unknown even when Gmail supplies a UTC delivery timestamp.
                results.append(Deadline(**base, uncertainty=uncertainty or "Relative calendar day needs the sender’s time zone"))
            elif relative[2] and relative[3] and "business" not in relative[3].casefold() and received.tzinfo:
                amount, unit = int(relative[2]), relative[3].casefold()
                delta = timedelta(hours=amount) if unit.startswith("hour") else timedelta(weeks=amount) if unit.startswith("week") else timedelta(days=amount)
                results.append(Deadline(**base, due=(received + delta).astimezone(UTC)))
            else:
                results.append(Deadline(**base, uncertainty="Relative date needs a calendar or explicit time zone"))
        else:
            results.append(Deadline(**base, uncertainty="No exact unambiguous date was stated"))
        if len(results) >= 12:
            break
    return tuple(results)


class Message(Model):
    id: str
    thread: str
    received: AwareDatetime
    sender: str = ""
    subject: str = ""
    body: str = ""
    auth_aligned: bool = False
    attachments: tuple[dict, ...] = ()


class Classification(Model):
    message_id: str
    thread: str
    received: AwareDatetime
    sender: str
    subject: str
    category: Kind
    confidence: float
    supporting_text: str
    employer: str | None = None
    role: str | None = None
    identifiers: tuple[str, ...] = ()
    deadlines: tuple[Deadline, ...] = ()
    ambiguity: str = ""
    review: bool = False
    auth_aligned: bool = False
    forwarded: bool = False
    attachments: tuple[dict, ...] = ()
    advisory: Kind | None = None
    do_not_contact: bool = False


def _sender(value: str) -> str:
    try:
        return email_address(parseaddr(value)[1])
    except ValueError:
        return ""


def from_gmail(row: dict) -> Message:
    identity, thread_id = google_id(row.get("id")), google_id(row.get("threadId"))
    payload = row.get("payload") or {}
    headers: dict[str, str] = {}
    for item in payload.get("headers", [])[:100]:
        if isinstance(item, dict) and isinstance(item.get("name"), str) and isinstance(item.get("value"), str):
            headers.setdefault(item["name"].casefold(), item["value"][:2000])
    sender = _sender(headers.get("from", ""))
    domain = sender.rpartition("@")[2].lower()
    authentication = headers.get("authentication-results", "")
    aligned = bool(domain and re.match(r"^mx\.google\.com\s*;", authentication, re.I) and
                   re.search(r"\bdmarc=pass\b[^;]*\bheader\.from=" + re.escape(domain) + r"(?=[;\s]|$)", authentication, re.I))
    parts, attachments = [], []
    stack = [(payload, 0)]
    count = 0
    while stack and count < 60:
        node, depth = stack.pop()
        count += 1
        body = node.get("body") or {}
        filename = node.get("filename")
        mime = node.get("mimeType") or ""
        if isinstance(filename, str) and filename:
            attachments.append({"name": filename[:160], "media": str(mime)[:80], "size": body.get("size") if type(body.get("size")) is int else None})
        elif mime in {"text/plain", "text/html"} and isinstance(body.get("data"), str) and len(body["data"]) <= 200_000:
            try:
                data = base64.urlsafe_b64decode(body["data"] + "=" * (-len(body["data"]) % 4)).decode("utf-8", "replace")
                parts.append((mime, plain_html(data) if mime == "text/html" else data))
            except ValueError:
                pass
        if depth < 8:
            stack.extend((part, depth + 1) for part in reversed(node.get("parts", [])[:60]) if isinstance(part, dict))
    plain = [text for mime, text in parts if mime == "text/plain"]
    try:
        received = datetime.fromtimestamp(int(row["internalDate"]) / 1000, UTC)
        if received > utcnow() + timedelta(days=1):
            raise ValueError
    except (ValueError, TypeError, KeyError, OverflowError, OSError) as exc:
        raise ValueError("Gmail returned an invalid message date") from exc
    return Message(id=identity, thread=thread_id, received=received, sender=sender, subject=headers.get("subject", "")[:350],
                   body="\n".join(plain or [text for _, text in parts])[:24000], auth_aligned=aligned, attachments=tuple(attachments))


def classify(message: Message, provider: ClassifierProvider | None = None) -> Classification:
    subject = message.subject
    forwarded = bool(re.match(r"\s*(?:fw|fwd):", subject, re.I) or re.search(r"(?im)^[- ]*forwarded message", message.body))
    current = re.split(r"(?im)^\s*(?:>|On .{1,100} wrote:|[- ]*forwarded message|[\w -]{0,20}original message)", message.body, maxsplit=1)[0]
    text = subject + "\n" + current.strip()
    danger = SUSPICIOUS.search(text)
    unsafe = any(UNSAFE_ATTACHMENT.search(str(item.get("name", ""))) for item in message.attachments)
    weird_link = False
    for link in re.findall(r"https?://[^\s<>]+", text)[:30]:
        try:
            part = urlsplit(link)
            weird_link |= bool(part.username or part.password or (part.hostname or "").startswith("xn--"))
        except ValueError:
            weird_link = True
    scores = {kind: 2 * bool(rule.search(subject)) + bool(rule.search(current)) for kind, rule in RULES.items()}
    subsets = {Kind.RECEIVED: {Kind.CONFIRMATION}, Kind.ASSESSMENT: {Kind.TECHNICAL}, Kind.OFFER: {Kind.OFFER_DEADLINE},
               Kind.INTERVIEW: {Kind.RESCHEDULED, Kind.CANCELLED, Kind.SCHEDULING}, Kind.INFORMATION: {Kind.SCHEDULING},
               Kind.OUTREACH: {Kind.REPLY}}
    for common, specific in subsets.items():
        if any(scores[item] >= scores[common] and scores[item] > 0 for item in specific):
            scores[common] = 0
    if scores[Kind.TECHNICAL] and scores[Kind.ASSESSMENT] and re.search(r"\b(?:complete|finish|submit|take)\b.{0,40}\b(?:coding|programming|take-home)\b", current, re.I):
        scores[Kind.TECHNICAL] = max(scores[Kind.TECHNICAL], scores[Kind.ASSESSMENT])
        scores[Kind.ASSESSMENT] = 0
    candidates = sorted(((score, kind) for kind, score in scores.items() if score), reverse=True)
    advisory = None
    ambiguity = ""
    if danger or unsafe or weird_link:
        category, confidence = Kind.SUSPICIOUS, 1.0
        proof = danger[0] if danger else ("Potentially unsafe attachment metadata" if unsafe else "Link identity requires review")
    elif candidates:
        score, category = candidates[0]
        if len(candidates) > 1 and candidates[1][0] == score:
            ambiguity = "Competing recruitment signals"
            category, confidence, proof = Kind.UNKNOWN, 0.4, subject
        else:
            confidence = 0.99 if score >= 2 else 0.87
            match = RULES[category].search(subject) or RULES[category].search(current)
            proof = match[0] if match else subject
    else:
        category = Kind.UNKNOWN if RECRUITMENT.search(text) or forwarded else Kind.OTHER
        confidence, proof = (0.42, subject) if category == Kind.UNKNOWN else (0.90, subject)
    if forwarded:
        ambiguity = "Forwarded content needs owner verification"
    if provider and category == Kind.UNKNOWN and candidates and not forwarded:
        identity = sha256(";".join(f"{kind}:{score}" for score, kind in candidates).encode())[:24]
        proposal = provider.classify(Hint(field_id=identity, label="Recruitment signals " + " ".join(str(kind) for _, kind in candidates)[:110], kind="mail-intent", choices=()))
        if (proposal and proposal.field_id == identity and proposal.confidence >= 0.95 and not proposal.human_review_required and not proposal.proposed_answer
                and not proposal.candidate_fact_refs and not proposal.contextual_constraints and proposal.semantic_category in {kind for _, kind in candidates}):
            advisory = Kind(proposal.semantic_category)
    employer, role = EMPLOYER.search(current), ROLE.search(current)
    times = deadlines(text, message.received, category) if category not in {Kind.OTHER, Kind.SUSPICIOUS} else ()
    return Classification(message_id=message.id, thread=message.thread, received=message.received, sender=message.sender,
                          subject=subject, category=category, confidence=confidence, supporting_text=proof[:300],
                          employer=employer[1].strip() if employer else None, role=role[1].strip() if role else None,
                          identifiers=tuple(dict.fromkeys(match[1] for match in IDENTIFIERS.finditer(text)))[:12], deadlines=times,
                          ambiguity=ambiguity, review=bool(ambiguity) or category in {Kind.UNKNOWN, Kind.SUSPICIOUS} or any(item.uncertainty for item in times),
                          auth_aligned=message.auth_aligned, forwarded=forwarded, attachments=message.attachments, advisory=advisory,
                          do_not_contact=bool(message.auth_aligned and not forwarded and not danger and re.search(
                              r"\b(?:do not|don['’]t|please stop) (?:contact(?:ing)?|email(?:ing)?) (?:me|us)(?: again)?\b", current, re.I)))
