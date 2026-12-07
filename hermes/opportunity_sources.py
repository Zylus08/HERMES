"""Reviewed employer identities and credentialless, bounded public opportunity connectors."""

import http.client
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

from pydantic import AwareDatetime, Field, field_validator, model_validator

from .adapters import plain_html, text
from .ingestion import posting_path
from .models import Availability, Job, Model, Platform, utcnow
from .portal_catalog import recognize
from .resolver import Links, official, sanitize
from .security import MOCK_HOST, PinnedHTTPS, RemoteUnavailable, UnsafeURL, checked_url, sha256


KEY = re.compile(r"[a-z0-9][a-z0-9_-]{0,79}\Z", re.I)
BOARD_KINDS = {"greenhouse", "lever", "ashby", "smartrecruiters"}
HTML_KINDS = {"careers", "workday", "workable"}
MAX_POSTINGS = 500
USER_AGENT = "HERMES/0.1"
LiteralRemote = Literal["remote", "onsite", "hybrid", "unknown"]


class Source(Model):
    kind: str
    url: str

    @field_validator("url")
    @classmethod
    def clean_source(cls, value: str) -> str:
        return sanitize(value)

    @model_validator(mode="after")
    def validate_source(self):
        if self.kind not in BOARD_KINDS | HTML_KINDS or sanitize(self.url) != self.url or urlsplit(self.url).hostname == MOCK_HOST:
            raise ValueError("Use one clean official careers or supported public board URL")
        parsed = urlsplit(self.url)
        hosts = {"greenhouse": {"job-boards.greenhouse.io", "boards.greenhouse.io"}, "lever": {"jobs.lever.co", "jobs.eu.lever.co"},
                 "ashby": {"jobs.ashbyhq.com"}, "smartrecruiters": {"careers.smartrecruiters.com", "jobs.smartrecruiters.com"}}
        if self.kind in hosts and (parsed.hostname not in hosts[self.kind] or not KEY.fullmatch(parsed.path.strip("/")) or parsed.query):
            raise ValueError("Supply the exact supported public board root URL and board slug")
        if self.kind in {"workday", "workable"} and recognize(self.url).family != self.kind:
            raise ValueError("Supply an official hosted careers surface for this portal")
        return self

    @property
    def key(self) -> str:
        if self.kind not in BOARD_KINDS:
            return self.url.rstrip("/")
        return f"{self.kind}:{'eu' if '.eu.' in (urlsplit(self.url).hostname or '') else 'global'}:{self.slug.casefold()}"

    @property
    def slug(self) -> str:
        return urlsplit(self.url).path.strip("/")


class Employer(Model):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,79}$")
    name: str = Field(min_length=2, max_length=160)
    website: str
    careers: str
    sources: tuple[Source, ...] = Field(default=(), max_length=6)
    aliases: tuple[str, ...] = ()
    parent: str | None = None
    recruiting_domains: tuple[str, ...] = ()
    provenance: str
    identity_basis: Literal["owner-reviewed", "official-board-only"] = "owner-reviewed"
    verified_at: AwareDatetime = Field(default_factory=utcnow)

    @field_validator("website", "careers", "provenance")
    @classmethod
    def clean_public_urls(cls, value: str) -> str:
        return sanitize(value)

    @model_validator(mode="after")
    def validate_employer(self):
        for url in (self.website, self.careers, self.provenance):
            if sanitize(url) != url or urlsplit(url).hostname == MOCK_HOST:
                raise ValueError("Employer identity needs verified, clean public source URLs")
        public_hosts = {urlsplit(url).hostname for url in (self.website, self.careers)}
        if any(row.kind == "careers" and urlsplit(row.url).hostname not in public_hosts for row in self.sources):
            raise ValueError("A generic careers source must belong to the reviewed employer or careers host")
        if len({source.key for source in self.sources}) != len(self.sources) or self.parent == self.id or self.verified_at > utcnow():
            raise ValueError("Employer source keys must be unique and provenance must be current")
        for address in self.recruiting_domains:
            if checked_url(f"https://{address}/").hostname != address.casefold() or any(char in address for char in "/:?#@"):
                raise ValueError("Recruitment domains must be exact reviewed public hostnames")
        return self


class Opportunity(Model):
    id: str
    employer_id: str
    source: str
    source_url: str
    posting_id: str
    job: Job
    location: str = ""
    employment_type: str = ""
    remote: LiteralRemote = "unknown"
    published: str | None = None
    deadline: str | None = None
    verified_at: AwareDatetime = Field(default_factory=utcnow)
    source_confidence: float = 1
    aliases: tuple[str, ...] = ()
    availability_evidence: str
    publication_state: str = "published"

    def digest(self) -> str:
        return sha256(self.model_dump_json(exclude={"verified_at", "availability_evidence", "aliases", "source_url"}).encode())


@dataclass(frozen=True)
class Response:
    status: int
    media: str = ""
    body: bytes = b""
    location: str | None = None
    retry_after: int = 0


@dataclass(frozen=True)
class Feed:
    openings: tuple[Opportunity, ...]
    complete: bool
    status: str
    retry_after: int = 0


Fetch = Callable[[str], Response]


def fetch_public(url: str) -> Response:
    if sanitize(url) != url or urlsplit(url).hostname == MOCK_HOST:
        raise UnsafeURL("Discovery requires a reviewed public HTTPS read URL")
    part = urlsplit(url)
    connection = PinnedHTTPS(part.hostname or "", timeout=8)
    try:
        connection.request("GET", part.path + ("?" + part.query if part.query else ""), headers={
            "User-Agent": USER_AGENT, "Accept": "application/json, text/html, application/xhtml+xml, text/plain", "Accept-Encoding": "identity"})
        response = connection.getresponse()
        media = response.headers.get_content_type()
        if response.status != 200:
            retry = response.headers.get("Retry-After", "")
            return Response(response.status, media, location=response.headers.get("Location"), retry_after=min(86400, int(retry)) if retry.isdecimal() and len(retry) <= 8 else 0)
        if media not in {"application/json", "text/html", "application/xhtml+xml", "text/plain"} or response.headers.get("Content-Encoding") not in {None, "identity"}:
            raise RemoteUnavailable("Discovery source did not return a supported public document")
        payload = response.read(8 * 1024 * 1024 + 1)
        if len(payload) > 8 * 1024 * 1024:
            raise RemoteUnavailable("Public discovery response exceeded the size limit")
        return Response(response.status, media, payload)
    except (OSError, http.client.HTTPException) as error:
        raise RemoteUnavailable("Public discovery read did not produce a result") from error
    finally:
        connection.close()


def _clean(raw: object) -> str | None:
    try:
        if isinstance(raw, str):
            clean = sanitize(raw)
            return clean if urlsplit(clean).hostname != MOCK_HOST else None
    except UnsafeURL:
        pass
    return None


def _date(raw: object) -> str | None:
    if not isinstance(raw, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:T[^ ]{1,31})?", raw):
        return None
    try:
        datetime.fromisoformat(raw)
        return raw
    except ValueError:
        return None


def _workplace(value: object) -> LiteralRemote:
    key = str(value).lower().replace("-", "").replace(" ", "")
    return "remote" if key == "remote" else "onsite" if key in {"onsite", "inoffice"} else "hybrid" if key == "hybrid" else "unknown"


def _operation(source: Source, offset: int = 0) -> str:
    root = source.slug
    if source.kind == "greenhouse":
        return f"https://boards-api.greenhouse.io/v1/boards/{root}/jobs?content=true"
    if source.kind == "lever":
        host = "api.eu.lever.co" if ".eu." in source.url else "api.lever.co"
        return f"https://{host}/v0/postings/{root}?mode=json&limit=100&skip={offset}"
    if source.kind == "ashby":
        return f"https://api.ashbyhq.com/posting-api/job-board/{root}"
    return f"https://api.smartrecruiters.com/v1/companies/{root}/postings?limit=50&offset={offset}"


def source_matches(source: Source, url: str) -> bool:
    if not url:
        return False
    direct = official(url)
    if source.kind in {"greenhouse", "lever", "ashby"}:
        return bool(direct and direct[1].rsplit(":", 1)[0] == source.key)
    if source.kind == "smartrecruiters":
        part = urlsplit(url)
        components = part.path.strip("/").split("/")
        return bool(recognize(url).identity and part.hostname == "jobs.smartrecruiters.com" and components[0].casefold() == source.slug.casefold())
    return (urlsplit(url).hostname == urlsplit(source.url).hostname and
            (source.kind == "careers" or recognize(url).family == source.kind))


def _build(employer: Employer, source: Source, provenance: str, raw: dict, *, origin: str = "feed") -> Opportunity | None:
    family = source.kind
    link: str | None
    apply: str | None
    location, employment, published, deadline = "", "", None, None
    remote: LiteralRemote = "unknown"
    aliases: list[str] = []
    proof = "Documented public feed lists the opening"
    status = Availability.ACTIVE
    if family == "greenhouse":
        identifier = str(raw.get("id", ""))
        if not re.fullmatch(r"\d{1,20}", identifier):
            return None
        link = f"https://job-boards.greenhouse.io/{source.slug}/jobs/{identifier}"
        alternate = _clean(raw.get("absolute_url"))
        if alternate and (source_matches(source, alternate) or urlsplit(alternate).hostname in {urlsplit(employer.website).hostname, urlsplit(employer.careers).hostname}):
            aliases.append(alternate)
        apply = alternate if alternate and source_matches(source, alternate) else link
        title = text(raw.get("title"))
        description = plain_html(raw.get("content"))
        place = raw.get("location")
        location = text(place.get("name")) if isinstance(place, dict) else ""
    elif family == "lever":
        link = _clean(raw.get("hostedUrl"))
        apply = _clean(raw.get("applyUrl"))
        title = text(raw.get("text"))
        categories = raw.get("categories")
        if isinstance(categories, dict):
            location, employment = text(categories.get("location")), text(categories.get("commitment"))
        remote = _workplace(raw.get("workplaceType"))
        sections = raw.get("lists")
        body = raw.get("descriptionPlain")
        description = body.strip() if isinstance(body, str) else plain_html(raw.get("description"))
        if isinstance(sections, list):
            description = "\n".join([description, *(f"{text(row.get('text')).rstrip(':')}:\n{plain_html(row.get('content'))}" for row in sections[:30] if isinstance(row, dict))])
    elif family == "ashby":
        link, apply = _clean(raw.get("jobUrl")), _clean(raw.get("applyUrl"))
        title, location, employment = text(raw.get("title")), text(raw.get("location")), text(raw.get("employmentType"))
        body = raw.get("descriptionPlain")
        description = body.strip() if isinstance(body, str) else plain_html(raw.get("descriptionHtml"))
        published = _date(raw.get("publishedAt"))
        remote = _workplace(raw.get("workplaceType"))
        if remote == "unknown" and raw.get("isRemote") is True:
            remote = "remote"
        if raw.get("isListed") is not True:
            status, proof = Availability.UNKNOWN, "Listing is absent from the public board view"
    elif family == "smartrecruiters":
        company = raw.get("company")
        if not isinstance(company, dict) or str(company.get("identifier", "")).casefold() != source.slug.casefold():
            return None
        link = _clean(raw.get("postingUrl") or raw.get("publicUrl"))
        apply = _clean(raw.get("applyUrl"))
        if not link and apply:
            link = apply.removesuffix("/apply")
        place, program = raw.get("location"), raw.get("typeOfEmployment")
        if isinstance(place, dict):
            location = ", ".join(filter(None, (text(place.get(key)) for key in ("city", "region", "country"))))
            remote = "remote" if place.get("remote") is True else "unknown"
        employment = text(program.get("label")) if isinstance(program, dict) else ""
        published, title = _date(raw.get("releasedDate")), text(raw.get("name"))
        ad = raw.get("jobAd") or {}
        sections = ad.get("sections", {}) if isinstance(ad, dict) else {}
        description = "\n".join(f"{text(row.get('title'))}:\n{plain_html(row.get('text'))}" for row in sections.values() if isinstance(row, dict)) if isinstance(sections, dict) else ""
    else:
        link = _clean(urljoin(provenance, raw["url"])) if isinstance(raw.get("url"), str) else None
        if not link and origin == "posting":
            link = provenance
        apply = link
        title, description = text(raw.get("title")), plain_html(raw.get("description"))
        published, deadline = _date(raw.get("datePosted")), _date(raw.get("validThrough"))
        employment = text(raw.get("employmentType"))
        remote = "remote" if raw.get("jobLocationType") == "TELECOMMUTE" else "unknown"
        loc = raw.get("jobLocation")
        address = loc.get("address") if isinstance(loc, dict) else None
        if isinstance(address, dict):
            location = ", ".join(filter(None, (text(address.get(key)) for key in ("addressLocality", "addressRegion", "addressCountry"))))
        proof = "JobPosting markup on the reviewed public career source"
    if not link or not title:
        return None
    identity = official(link)
    selected = next((item for item in employer.sources if item.kind in BOARD_KINDS and source_matches(item, link)), None)
    same_source = source_matches(source, link)
    if not same_source and (family in BOARD_KINDS or not selected):
        return None
    portal = recognize(link)
    canonical = identity[1] if identity else portal.identity or link
    if apply:
        apply_match = official(apply)
        if apply != link and (not source_matches(selected or source, apply) or (apply_match[1] if apply_match else recognize(apply).identity) != canonical):
            apply = None
    if deadline and deadline[:10] < utcnow().date().isoformat():
        status, proof = Availability.CLOSED, "Explicit posting deadline has passed"
    job = Job(platform=identity[2] if identity else "tenant-static", key=canonical, url=link, employer=employer.name, role=title,
              description=description[:30000], availability=status, apply_url=apply or link)
    posting = posting_path(link, identity[2])[1] if identity else canonical.rsplit(":", 1)[-1] if portal.identity else link
    return Opportunity(id=sha256((employer.id + "|" + canonical).encode())[:32], employer_id=employer.id, source=source.key,
                       source_url=provenance, posting_id=posting, job=job, location=location, employment_type=employment, remote=remote,
                       published=published, deadline=deadline, source_confidence=0.9 if family in HTML_KINDS else 1,
                       aliases=tuple(sorted(set([link, apply or link, *aliases]))), availability_evidence=proof,
                       publication_state="expired" if status == Availability.CLOSED else "unlisted" if status == Availability.UNKNOWN else "published")


def _bounded_read(url: str, fetch: Fetch) -> Response:
    host = urlsplit(url).hostname
    for _ in range(3):
        reply = fetch(url)
        if reply.status not in {301, 302, 303, 307, 308}:
            return reply
        target = _clean(urljoin(url, reply.location or ""))
        if not target or urlsplit(target).hostname != host or target == url:
            raise RemoteUnavailable("Discovery source redirected outside its reviewed host")
        url = target
    raise RemoteUnavailable("Discovery redirect limit reached")


def _failure(status: int) -> str:
    return {401: "authentication-required", 403: "access-restricted", 404: "source-unavailable", 410: "source-unavailable", 429: "rate-limited"}.get(status, "temporarily-unavailable")


def _html(employer: Employer, source: Source, fetch: Fetch) -> Feed:
    host = urlsplit(source.url).hostname
    url = f"https://{host}/robots.txt"
    robots = _bounded_read(url, fetch)
    if robots.status not in {200, 404, 410}:
        return Feed((), False, _failure(robots.status), robots.retry_after)
    rules = RobotFileParser(url)
    rules.parse(robots.body.decode("utf-8", "replace").splitlines()[:5000] if robots.status == 200 else [])
    if not rules.can_fetch(USER_AGENT, source.url):
        return Feed((), False, "public-source-disallows-crawler")
    reply = _bounded_read(source.url, fetch)
    if reply.status != 200 or reply.media not in {"text/html", "application/xhtml+xml"}:
        return Feed((), False, _failure(reply.status), reply.retry_after)
    parser = Links()
    parser.feed(reply.body.decode("utf-8", "replace"))
    known = [_build(employer, source, source.url, row, origin="posting" if len(parser.postings) == 1 else "listing") for row in parser.postings]
    if not any(known):
        links = []
        for path in parser.urls:
            candidate = _clean(urljoin(source.url, path))
            if (candidate and candidate != source.url and source_matches(source, candidate) and rules.can_fetch(USER_AGENT, candidate)
                    and (recognize(candidate).identity or re.search(r"/(?:jobs?|openings?|positions?)/[^/?#]+", urlsplit(candidate).path, re.I))):
                links.append(candidate)
        for candidate in list(dict.fromkeys(links))[:8]:
            detail = _bounded_read(candidate, fetch)
            if detail.status == 429:
                return Feed(tuple(row for row in known if row), False, "rate-limited", detail.retry_after)
            if detail.status != 200 or detail.media not in {"text/html", "application/xhtml+xml"}:
                continue
            posting = Links()
            posting.feed(detail.body.decode("utf-8", "replace"))
            if len(posting.postings) == 1:
                known.append(_build(employer, source, candidate, posting.postings[0], origin="posting"))
    found = tuple(row for row in known if row)
    return Feed(found, False, "listed" if found else "manual-search")


def list_openings(employer: Employer, source: Source, fetch: Fetch = fetch_public) -> Feed:
    try:
        if source.kind in HTML_KINDS:
            return _html(employer, source, fetch)
        items: list[Opportunity] = []
        complete = False
        limit = 100 if source.kind == "lever" else 50
        pages = 3 if source.kind in {"lever", "smartrecruiters"} else 1
        invalid = False
        detail_budget = 8
        for page in range(pages):
            url = _operation(source, page * limit)
            response = _bounded_read(url, fetch)
            if response.status != 200 or response.media != "application/json":
                return Feed(tuple(items), False, _failure(response.status), response.retry_after)
            data = json.loads(response.body)
            rows = data if source.kind == "lever" else data.get("content" if source.kind == "smartrecruiters" else "jobs") if isinstance(data, dict) else None
            if not isinstance(rows, list):
                return Feed(tuple(items), False, "unsupported-response")
            for row in rows[:MAX_POSTINGS]:
                if not isinstance(row, dict):
                    invalid = True
                    continue
                provenance = url
                item = _build(employer, source, provenance, row)
                if not item and source.kind == "smartrecruiters" and detail_budget:
                    identifier = str(row.get("id", ""))
                    if re.fullmatch(r"\d{1,20}", identifier):
                        detail_budget -= 1
                        provenance = f"https://api.smartrecruiters.com/v1/companies/{source.slug}/postings/{identifier}"
                        detail = _bounded_read(provenance, fetch)
                        if detail.status == 429:
                            return Feed(tuple(items), False, "rate-limited", detail.retry_after)
                        if detail.status == 200 and detail.media == "application/json":
                            content = json.loads(detail.body)
                            if isinstance(content, dict) and str(content.get("id")) == identifier:
                                item = _build(employer, source, provenance, content)
                if item:
                    if source.kind == "lever" and str(row.get("id", "")).casefold() != item.posting_id.casefold():
                        invalid = True
                        continue
                    items.append(item)
                else:
                    invalid = True
            if pages == 1:
                meta = data.get("meta", {}) if isinstance(data, dict) else {}
                total = meta.get("total") if isinstance(meta, dict) else None
                complete = len(rows) <= MAX_POSTINGS and (source.kind != "greenhouse" or type(total) is int and total == len(rows))
                break
            if len(rows) < limit or source.kind == "smartrecruiters" and isinstance(data, dict) and type(data.get("totalFound")) is int and data["totalFound"] <= page * limit + len(rows):
                complete = True
                break
        return Feed(tuple(items[:MAX_POSTINGS]), complete and not invalid, "listed" if items or complete and not invalid else "manual-search")
    except (ValueError, RecursionError, RemoteUnavailable) as error:
        return Feed((), False, "access-restricted" if isinstance(error, UnsafeURL) else "source-unavailable")
