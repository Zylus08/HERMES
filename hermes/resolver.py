"""Public link resolution, with no browser, cookies, credentials or candidate data."""

import http.client
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import parse_qsl, unquote, urljoin, urlsplit, urlunsplit

from .ingestion import detect, normalize
from .models import Model, Platform, utcnow
from .portal_catalog import recognize
from .security import MOCK_HOST, PinnedHTTPS, RemoteUnavailable, UnsafeURL, checked_url


LIMIT = 2 * 1024 * 1024
REDIRECTS = {301, 302, 303, 307, 308}
TRACKING = {"gh_src", "fbclid", "gclid", "msclkid", "trk", "tracking", "lever-origin", "lever-source"}
SECRET_PARAMETER = re.compile(r"(?:^|[_\-.])(token|secret|session|password|passwd|key|signature|credential|authorization|auth|otp|code|email|state|ticket|sso)(?:$|[_\-.])|^(?:accesstoken|refreshtoken|apikey|sessionid|authorizationcode|emailaddress|ssoticket|invitecode)$", re.I)


@dataclass(frozen=True)
class HTTPResult:
    status: int
    media: str = ""
    body: bytes = b""
    location: str | None = None


def sanitize(source: str) -> str:
    source = source.strip()
    if not source or not source.isascii() or len(source) > 4096 or any(char.isspace() or ord(char) < 33 or ord(char) == 127 for char in source):
        raise UnsafeURL("Use a bounded HTTPS link without whitespace or control characters")
    try:
        part = urlsplit(source)
    except ValueError as exc:
        raise UnsafeURL("Malformed application link") from exc
    origin_path = checked_url(urlunsplit((part.scheme, part.netloc, part.path, "", "")))
    if part.fragment and (SECRET_PARAMETER.search(unquote(part.fragment)) or "=" in part.fragment or part.fragment.startswith(("/", "!"))):
        raise UnsafeURL("This link contains an opaque fragment. Open it manually in your browser")
    query: list[str] = []
    for raw in part.query.split("&"):
        if not raw:
            continue
        wire_key, _, wire_value = raw.partition("=")
        key = unquote(wire_key).casefold()
        value = unquote(wire_value)
        greenhouse_id = (origin_path.hostname in {"boards.greenhouse.io", "job-boards.greenhouse.io"}
                         and origin_path.path in {"/embed/job_app", "/embed/job_board"}
                         and key == "token" and re.fullmatch(r"[0-9]{1,20}", value))
        nested = unquote(value)
        credentialled_nested_query = any(SECRET_PARAMETER.search(match) for match in re.findall(r"[?&#]([^=&#?]{1,80})=", nested))
        if (re.search(r"[\x00-\x1f\x7f\\]", key + nested) or "%" in key or "@" in nested or credentialled_nested_query
                or (SECRET_PARAMETER.search(key) and not greenhouse_id)):
            raise UnsafeURL("This link may contain credentials or personal data. Open it manually")
        if key not in TRACKING and not key.startswith("utm_"):
            query.append(raw)
    return urlunsplit(("https", origin_path.hostname or "", origin_path.path or "/", "&".join(query), ""))


def request_public(method: str, source: str, *, body: bytes | None = None, media: str | None = None) -> HTTPResult:
    """Single pinned HTTPS request. Callers authorize destinations and handle redirects."""
    if method not in {"GET", "POST"} or (method == "GET" and (body is not None or media is not None)):
        raise ValueError("Unsupported public HTTP operation")
    clean = sanitize(source)
    part = urlsplit(clean)
    host = part.hostname or ""
    if host == MOCK_HOST:
        raise UnsafeURL("Synthetic fixture URLs cannot use public transport")
    if body is not None and len(body) > 10 * 1024 * 1024:
        raise ValueError("Application request exceeds the size limit")
    target = urlunsplit(("", "", part.path, part.query, ""))
    connection = PinnedHTTPS(host, timeout=6)
    try:
        headers = {"Accept": "text/html, application/xhtml+xml", "Accept-Encoding": "identity", "User-Agent": "HERMES/0.1"}
        if media:
            headers["Content-Type"] = media
        connection.request(method, target, body=body, headers=headers)
        response = connection.getresponse()
        media_type = response.headers.get_content_type()
        if response.status in REDIRECTS:
            return HTTPResult(response.status, media_type, location=response.getheader("Location"))
        if media_type not in {"text/html", "application/xhtml+xml"} or response.getheader("Content-Encoding") not in {None, "identity"}:
            return HTTPResult(response.status, media_type)
        payload = response.read(LIMIT + 1)
        if len(payload) > LIMIT:
            raise RemoteUnavailable("Public response exceeded the inspection limit")
        return HTTPResult(response.status, media_type, payload)
    except (OSError, http.client.HTTPException) as exc:
        raise RemoteUnavailable("Public HTTPS request did not produce a usable response") from exc
    finally:
        connection.close()


class Resolution(Model):
    url: str
    official_url: str | None = None
    canonical_key: str
    platform: Platform | None = None
    page_type: str
    state: str
    reason: str
    hops: tuple[str, ...] = ()
    family: str | None = None
    posting: dict[str, str] | None = None


class Links(HTMLParser):
    def __init__(self, *, visible_only: bool = False) -> None:
        super().__init__()
        self.urls: list[str] = []
        self.postings: list[dict] = []
        self._json: list[str] | None = None
        self._visible_only = visible_only
        self._hidden: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if self._visible_only:
            void = tag in {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
            hidden = bool(self._hidden or tag in {"template", "noscript", "iframe"} or "hidden" in values
                          or values.get("aria-hidden") == "true"
                          or re.search(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", values.get("style") or "", re.I))
            if hidden and not void:
                self._hidden.append(tag)
            if hidden or tag not in {"a", "script"}:
                return
        if tag == "script" and values.get("type") == "application/ld+json" and len(self.postings) < 10:
            self._json = []
        href = values.get("href") if tag == "a" or (tag == "link" and values.get("rel") == "canonical") else values.get("src") if tag == "iframe" else None
        if href and len(self.urls) < 100:
            self.urls.append(href)

    def handle_data(self, data: str) -> None:
        if self._json is not None:
            self._json.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._hidden:
            if tag in self._hidden:
                while self._hidden.pop() != tag:
                    pass
            return
        if tag != "script" or self._json is None:
            return
        source, self._json = "".join(self._json), None
        if len(source) > 200_000:
            return
        try:
            value = json.loads(source)
        except (RecursionError, ValueError):
            return
        records = value.get("@graph", [value]) if isinstance(value, dict) else value
        if isinstance(records, list):
            self.postings.extend(row for row in records[:50] if isinstance(row, dict) and row.get("@type") == "JobPosting")


def _posting(parser: Links) -> dict[str, str] | None:
    if len(parser.postings) != 1:
        return None
    row = parser.postings[0]
    org = row.get("hiringOrganization")
    entries = (("role", row.get("title"), 300), ("description", row.get("description"), 30000),
               ("employer", org.get("name") if isinstance(org, dict) else None, 300), ("valid_through", row.get("validThrough"), 40))
    return {key: val.strip()[:limit] for key, val, limit in entries if isinstance(val, str) and val.strip()}


def official(source: str) -> tuple[str, str, Platform, str] | None:
    url = sanitize(source)
    part = urlsplit(url)
    platform = detect(url)
    if platform is None or part.hostname == MOCK_HOST:
        return None
    kind = "application" if part.path.rstrip("/").endswith(("/apply", "/application", "/job_app")) else "posting"
    if platform == Platform.GREENHOUSE and part.path == "/embed/job_app":
        pairs = parse_qsl(part.query, keep_blank_values=True)
        data = dict(pairs)
        board, token = data.get("for", ""), data.get("token", "")
        unique = sum(key == "for" for key, _ in pairs) == sum(key == "token" for key, _ in pairs) == 1
        if not unique or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", board) or not re.fullmatch(r"[0-9]{1,20}", token):
            return None
        _, key = normalize(f"https://job-boards.greenhouse.io/{board}/jobs/{token}")
        return url, key, platform, kind
    try:
        _, key = normalize(url)
    except UnsafeURL:
        return None
    return url, key, platform, kind


def resolve(source: str, fetch: Callable[[str], HTTPResult] | None = None, *, max_hops: int = 4,
            visible_only: bool = False) -> Resolution:
    if not 0 <= max_hops <= 5:
        raise ValueError("Public link resolution allows up to five redirects")
    initial = current = sanitize(source)
    if urlsplit(initial).hostname == MOCK_HOST:
        raise UnsafeURL("Use the mock queue for synthetic URLs")
    fetch = fetch or (lambda url: request_public("GET", url))
    visited: list[str] = []
    for _ in range(max_hops + 1):
        if current in visited:
            raise UnsafeURL("Redirect loop blocked")
        visited.append(current)
        direct = official(current)
        if direct:
            url, key, platform, kind = direct
            return Resolution(url=current, official_url=url, canonical_key=key, platform=platform, page_type=kind,
                              state="RESOLVED", reason="official-posting-identity", hops=tuple(visited))
        result = fetch(current)
        portal = recognize(current)
        if result.status in REDIRECTS:
            if not result.location:
                raise UnsafeURL("Redirect without a destination")
            current = sanitize(urljoin(current, result.location))
            if urlsplit(current).hostname == MOCK_HOST:
                raise UnsafeURL("Synthetic redirect destination blocked")
            continue
        if result.status in {404, 410, 401, 403, 429} or result.status >= 500:
            status = {404: "INACCESSIBLE", 410: "EXPIRED", 401: "AUTHENTICATION_REQUIRED", 403: "ACCESS_BLOCKED", 429: "RETRYABLE"}
            return Resolution(url=current, canonical_key=portal.identity or current, page_type=portal.page, state=status.get(result.status, "RETRYABLE"),
                              reason=f"public-http-{result.status}", hops=tuple(visited), family=portal.family)
        parser = Links(visible_only=visible_only)
        if result.status == 200 and result.media in {"text/html", "application/xhtml+xml"}:
            parser.feed(result.body.decode("utf-8", errors="replace"))
        candidates: dict[str, tuple[str, str, Platform, str]] = {}
        for href in parser.urls:
            try:
                match = official(urljoin(current, href))
            except UnsafeURL:
                continue
            if match:
                prior = candidates.get(match[1])
                if prior is None or match[3] == "application":
                    candidates[match[1]] = match
        if len(candidates) == 1:
            url, key, platform, kind = next(iter(candidates.values()))
            return Resolution(url=current, official_url=url, canonical_key=key, platform=platform, page_type=kind,
                              state="RESOLVED", reason="single-official-link-on-public-page", hops=tuple(visited))
        if portal.identity and not candidates:
            posting = _posting(parser)
            deadline = (posting or {}).get("valid_through", "")[:10]
            expired = re.fullmatch(r"\d{4}-\d{2}-\d{2}", deadline) and deadline < utcnow().date().isoformat()
            return Resolution(url=current, canonical_key=portal.identity, page_type=portal.page, family=portal.family, posting=posting,
                              state="EXPIRED" if expired else "RESOLVED", reason="recognized-portal-manual-application", hops=tuple(visited))
        reason = "multiple-postings-choose-an-exact-link" if candidates else "no-supported-posting-link-use-manual-handoff"
        return Resolution(url=current, canonical_key=initial, page_type="landing", state="UNSUPPORTED", reason=reason, hops=tuple(visited), family=portal.family)
    raise UnsafeURL("Public redirect limit reached")
