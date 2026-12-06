from dataclasses import dataclass
from html import unescape
from html.parser import HTMLParser
from typing import Any, Callable
from urllib.parse import urlsplit

from .ingestion import normalize, posting_path
from .models import Availability, Job, Platform
from .security import RemoteUnavailable, UnsafeURL, get_public_json


class TextOnly(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.ignored = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "template"}:
            self.ignored += 1
        elif tag in {"p", "br", "li", "div", "h2", "h3"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "template"} and self.ignored:
            self.ignored -= 1

    def handle_data(self, data: str) -> None:
        if not self.ignored:
            self.parts.append(data)


def text(value: object, limit: int = 300) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


def plain_html(value: object) -> str:
    if not isinstance(value, str):
        return ""
    parser = TextOnly()
    parser.feed(unescape(value[:200_000]))
    return "\n".join(" ".join(line.split()) for line in "".join(parser.parts).splitlines() if line.strip())[:30_000]


@dataclass(frozen=True)
class Adapter:
    platform: Platform
    story: str
    form: str
    apply_button: str
    submit_button: str
    confirmation: str

    def lookup(self, url: str, fetch: Callable[[str], tuple[int, object]] = get_public_json) -> Job:
        board, identifier = posting_path(url, self.platform)
        _, key = normalize(url)
        host = urlsplit(url).hostname or ""
        if self.platform == Platform.GREENHOUSE:
            endpoint = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{identifier}?questions=true"
            if ".eu." in host:
                # The EU public API host is deliberately outside the verified allowlist.
                return Job(platform=self.platform, key=key, url=url, employer=board, role="",
                           availability=Availability.UNKNOWN)
        elif self.platform == Platform.LEVER:
            api = "api.eu.lever.co" if ".eu." in host else "api.lever.co"
            endpoint = f"https://{api}/v0/postings/{board}/{identifier}?mode=json"
        else:
            endpoint = f"https://api.ashbyhq.com/posting-api/job-board/{board}"
        try:
            status, raw = fetch(endpoint)
        except RemoteUnavailable:
            status, raw = 503, None
        if status == 200 and isinstance(raw, dict):
            values = self._extract(raw, identifier, key)
        else:
            values = {"availability": self._status(status)}
        details: dict[str, Any] = {"platform": self.platform, "key": key, "url": url, "employer": board, "role": ""}
        details.update(values)
        return Job.model_validate(details)

    @staticmethod
    def _status(status: int) -> Availability:
        if status == 401:
            return Availability.AUTHENTICATION
        if status in {403, 404}:
            return Availability.INACCESSIBLE
        if status == 410:
            return Availability.CLOSED
        if status in {408, 429} or status >= 500:
            return Availability.TEMPORARY
        return Availability.UNKNOWN

    @staticmethod
    def _same_posting(value: object, key: str) -> str | None:
        if isinstance(value, str):
            try:
                candidate, match = normalize(value)
                if match == key:
                    return candidate
            except UnsafeURL:
                pass
        return None

    def _extract(self, data: dict[str, Any], identifier: str, key: str) -> dict[str, Any]:
        availability = Availability.UNKNOWN
        employer = ""
        if self.platform == Platform.ASHBY:
            jobs = data.get("jobs")
            if not isinstance(jobs, list):
                return {"availability": availability}
            posting = next((entry for entry in jobs if isinstance(entry, dict) and self._same_posting(entry.get("jobUrl"), key)), None)
            if posting is None:
                return {"availability": availability}
            data = posting
            title = text(data.get("title"))
            apply = self._same_posting(data.get("applyUrl"), key)
            raw_description = data.get("descriptionPlain")
            description = raw_description.strip()[:30_000] if isinstance(raw_description, str) and raw_description.strip() else plain_html(data.get("descriptionHtml"))
            if title and apply and data.get("isListed") is True:
                availability = Availability.ACTIVE
        elif self.platform == Platform.LEVER:
            title = text(data.get("text"))
            apply = self._same_posting(data.get("applyUrl"), key)
            raw_description = data.get("descriptionPlain")
            description = raw_description.strip()[:24_000] if isinstance(raw_description, str) else ""
            lists = data.get("lists")
            if isinstance(lists, list):
                sections = [f"{text(part.get('text')).rstrip(':')}:\n{plain_html(part.get('content'))}" for part in lists[:30] if isinstance(part, dict)]
                description = "\n".join([description, *sections])[:30_000]
            if str(data.get("id", "")).lower() == identifier and title and apply:
                availability = Availability.ACTIVE
        else:
            title = text(data.get("title"))
            apply = self._same_posting(data.get("absolute_url"), key)
            description = plain_html(data.get("content"))
            employer = text(data.get("company_name"))
            if str(data.get("id", "")) == identifier and title and description:
                availability = Availability.ACTIVE
        details = {"role": title, "description": description, "apply_url": apply, "availability": availability}
        if employer:
            details["employer"] = employer
        return details


ADAPTERS = {
    Platform.GREENHOUSE: Adapter(Platform.GREENHOUSE, "#content", "#application-form", "Apply for this job", "Submit application", "Your application was submitted"),
    Platform.LEVER: Adapter(Platform.LEVER, ".posting-description", "form.application-form", "Apply for this position", "Submit my application", "Application submitted"),
    Platform.ASHBY: Adapter(Platform.ASHBY, "[data-posting-description]", "form[data-application]", "Application", "Submit Application", "Application received"),
}
