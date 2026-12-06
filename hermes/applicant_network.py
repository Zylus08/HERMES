"""Fail-closed bridge for a browser which has no direct network access."""

import http.client
import re
from collections import defaultdict
from dataclasses import dataclass
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from typing import Callable, Protocol
from urllib.parse import urlsplit

from playwright.sync_api import Page, Route

from .applicant_policy import BrowserBlocked, BrowserManifest, BrowserPermission
from .resolver import sanitize
from .security import PinnedHTTPS, RemoteUnavailable, sha256


MAX_PACKET = 9 * 1024 * 1024
MAX_PAGE = 2 * 1024 * 1024
MEDIA = {"text/html", "application/xhtml+xml", "text/css", "application/javascript", "text/javascript"}
SAFE_RESPONSE = ("default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                 "connect-src 'none'; img-src 'none'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'; worker-src 'none'")
COOKIE = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,64}=[A-Za-z0-9_.~+%/-]{1,350}\Z")


@dataclass(frozen=True)
class BrowserResponse:
    status: int
    body: bytes
    content_type: str
    set_cookie: str | None = None
    original_policy: str | None = None


class BrowserTransport(Protocol):
    def __call__(self, method: str, url: str, body: bytes | None, headers: dict[str, str]) -> BrowserResponse: ...


def pinned_browser_transport(method: str, url: str, body: bytes | None, headers: dict[str, str]) -> BrowserResponse:
    if sanitize(url) != url or method not in {"GET", "POST"} or (method == "GET" and body is not None):
        raise BrowserBlocked("Unsupported applicant transport request")
    uri = urlsplit(url)
    connection = PinnedHTTPS(uri.hostname or "", timeout=8)
    try:
        target = uri.path + (f"?{uri.query}" if uri.query else "")
        connection.request(method, target, body, {"User-Agent": "HERMES/0.1", "Accept-Encoding": "identity", **headers})
        response = connection.getresponse()
        media = response.headers.get_content_type()
        raw = response.read(MAX_PAGE + 1) if media in MEDIA and response.getheader("Content-Encoding") in (None, "identity") else b""
        if len(raw) > MAX_PAGE:
            raise RemoteUnavailable("Applicant response exceeded the bounded size")
        cookies = response.headers.get_all("Set-Cookie") or []
        original = response.headers.get_all("Content-Security-Policy") or []
        return BrowserResponse(response.status, raw, media, cookies[0] if len(cookies) == 1 else None, ", ".join(original) or None)
    except (OSError, http.client.HTTPException) as error:
        raise RemoteUnavailable("Applicant HTTPS operation did not return a usable response") from error
    finally:
        connection.close()


def matches_body(manifest: BrowserManifest, body: bytes, content_type: str) -> bool:
    if len(body) > MAX_PACKET or not re.fullmatch(r"multipart/form-data; boundary=[A-Za-z0-9-]{1,70}", content_type):
        return False
    packet = BytesParser(policy=policy.default).parsebytes(f"Content-Type: {content_type}\r\n\r\n".encode() + body)
    if not isinstance(packet, EmailMessage) or not packet.is_multipart() or packet.defects:
        return False
    actual: dict[str, list[tuple[bytes, bool]]] = defaultdict(list)
    for part in packet.iter_parts():
        name = part.get_param("name", header="content-disposition")
        value = part.get_payload(decode=True)
        if not isinstance(name, str) or not isinstance(value, bytes) or part.is_multipart():
            return False
        actual[name].append((value, bool(part.get_filename())))
    expected: dict[str, list[tuple[bytes, bool]]] = {name: [(value.encode(), False)] for name, value in manifest.hidden}
    for item in manifest.fields:
        action = item.action
        if action.action == "upload":
            parts = actual.get(item.field.name, [])
            if len(parts) != 1 or not parts[0][1] or sha256(parts[0][0]) != manifest.resume_sha256:
                return False
            expected[item.field.name] = parts
        elif action.values:
            expected[item.field.name] = [(value.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n").encode(), False) for value in action.values]
    return dict(actual) == expected


class BrowserBridge:
    def __init__(self, permission: BrowserPermission, transport: BrowserTransport, stopped: Callable[[], bool]):
        self.permission = permission
        self.transport = transport
        self.stopped = stopped
        self.page: Page | None = None
        self.frozen = False
        self.owner_auth = False
        self.cache: dict[str, BrowserResponse] = {}
        self.cookie = ""
        self.blocked = 0
        self.arm: tuple[BrowserManifest, Callable[[], str]] | None = None
        self.attempt: str | None = None
        self.result: BrowserResponse | None = None
        self.error: str | None = None

    def _read_cookie(self, route: Route) -> str:
        names = set(self.permission.cookie_names)
        values = (route.request.all_headers().get("cookie", "")).split(";")
        return "; ".join(field for token in values if (field := token.strip()) and COOKIE.fullmatch(field) and field.split("=", 1)[0] in names)

    def freeze(self, cookie: str) -> None:
        self.cookie = cookie
        self.frozen = True

    def validated_cookies(self) -> str:
        if not self.page:
            return ""
        cookies = self.page.context.cookies(self.permission.entry_url)
        names = set(self.permission.cookie_names)
        values = [f'{item["name"]}={item["value"]}' for item in cookies if item["name"] in names and item["secure"] and item["httpOnly"]
                  and item["domain"] == urlsplit(self.permission.entry_url).hostname]
        return "; ".join(value for value in values if COOKIE.fullmatch(value))

    def _deny(self, route: Route) -> None:
        self.blocked += 1
        route.abort()

    def route(self, route: Route) -> None:
        request = route.request
        if self.page is None or request.frame != self.page.main_frame or request.resource_type not in {"document", "script", "stylesheet"}:
            self._deny(route)
            return
        if not self.permission.current or self.stopped():
            self._deny(route)
            return
        try:
            url = request.url
            if sanitize(url) != url or "https://" + (urlsplit(url).hostname or "") != self.permission.origin:
                self._deny(route)
                return
            response = self._dispatch(route, url)
        except (ValueError, BrowserBlocked, RemoteUnavailable, OSError) as exc:
            self.error = str(exc)
            self._deny(route)
            return
        if response is None:
            self._deny(route)
            return
        if response.status in {300, 301, 302, 303, 305, 307, 308}:
            self.error = "Applicant redirect requires manual review"
            self._deny(route)
            return
        csp = SAFE_RESPONSE + (", " + response.original_policy if response.original_policy else "")
        headers = {"Content-Security-Policy": csp, "Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
                   "X-Content-Type-Options": "nosniff", "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()"}
        if not self.frozen and response.set_cookie and "session" in self.permission.operations:
            split = response.set_cookie.split(";")
            cookie = split[0].strip()
            flags = {value.strip().casefold() for value in split[1:]}
            if (COOKIE.fullmatch(cookie) and cookie.split("=", 1)[0] in self.permission.cookie_names
                    and {"secure", "httponly", "samesite=strict"} <= flags and not any(flag.startswith("domain=") for flag in flags)):
                headers["Set-Cookie"] = response.set_cookie
        route.fulfill(status=response.status, body=response.body, content_type=response.content_type or "text/plain", headers=headers)

    def _dispatch(self, route: Route, url: str) -> BrowserResponse | None:
        request = route.request
        if request.method == "GET":
            if url not in self.permission.approved_reads or url in self.permission.auth_reads and not self.owner_auth:
                return None
            if self.frozen:
                return self.cache.get(url)
            cookie = self._read_cookie(route)
            response = self.transport("GET", url, None, {"Cookie": cookie} if cookie else {})
            if response.content_type not in MEDIA and response.status == 200:
                raise BrowserBlocked("Unexpected applicant resource content type")
            if response.status == 200:
                self.cache[url] = response
            return response
        if request.method != "POST" or request.resource_type != "document" or not self.frozen or self.arm is None or self.attempt:
            return None
        manifest, admit = self.arm
        if url != manifest.destination or self.page is None or self.page.url != manifest.page_url:
            return None
        body = request.post_data_buffer or b""
        media = request.headers.get("content-type", "")
        if not matches_body(manifest, body, media):
            self.error = "Actual browser form data differs from the approved manifest"
            return None
        self.permission.check("submit")
        self.attempt = admit()
        self.arm = None
        headers = {"Content-Type": media, "Origin": self.permission.origin, "Referer": manifest.page_url}
        if self.cookie:
            headers["Cookie"] = self.cookie
        self.result = self.transport("POST", url, body, headers)
        return self.result
