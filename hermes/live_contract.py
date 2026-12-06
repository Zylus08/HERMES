"""Independent permission and form contract for a narrowly supported tenant surface."""

import re
from datetime import date
from html.parser import HTMLParser
from typing import Literal
from urllib.parse import urljoin, urlsplit
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from .models import Category, Model, Requirement, Role, utcnow
from .ingestion import HOSTS
from .resolver import HTTPResult, official, sanitize
from .security import MOCK_HOST, sha256
from enum import StrEnum


class Scope(StrEnum):
    MOCK = "MOCK"
    LIVE_READ_ONLY = "LIVE_READ_ONLY"
    LIVE_PREPARE = "LIVE_PREPARE"
    LIVE_SUPERVISED_SUBMIT = "LIVE_SUPERVISED_SUBMIT"
    LIVE_BATCH_AUTHORIZED = "LIVE_BATCH_AUTHORIZED"


WRITES = {Scope.LIVE_SUPERVISED_SUBMIT, Scope.LIVE_BATCH_AUTHORIZED}
NAME = r"^[A-Za-z][A-Za-z0-9_.-]{0,79}$"


class LiveBlocked(RuntimeError):
    """A safe, actionable blocker with no third-party response text."""


class Binding(Model):
    name: str = Field(pattern=NAME)
    label: str = Field(default="", max_length=160)
    kind: Literal["text", "email", "tel", "url", "number", "date", "textarea", "file", "hidden"]
    static_value: str | None = Field(default=None, max_length=160)

    @model_validator(mode="after")
    def validate_binding(self) -> "Binding":
        if self.kind == "hidden":
            if not self.static_value or self.label:
                raise ValueError("Hidden controls require an explicitly reviewed constant")
        elif not self.label or self.static_value is not None:
            raise ValueError("Applicant controls require a reviewed label and verified local data")
        return self


class Capability(Model):
    id: str = Field(pattern=r"^[a-z][a-z0-9-]{0,49}$")
    platform: Literal["tenant-static"] = "tenant-static"
    employer: str = Field(min_length=1, max_length=160)
    job_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    role: Role
    title: str = Field(min_length=1, max_length=160)
    domains: tuple[str, ...] = Field(min_length=1, max_length=1)
    listing_url: str
    form_url: str
    submit_url: str
    permission_reference: str = Field(min_length=3, max_length=300)
    permitted_workflow: str = Field(min_length=3, max_length=300)
    operations: frozenset[Scope] = Field(min_length=1)
    restrictions: tuple[str, ...] = Field(min_length=1, max_length=15)
    permission_verified_on: date
    expires_at: AwareDatetime
    controls: tuple[Binding, ...] = Field(min_length=2, max_length=60)
    requirements: tuple[Requirement, ...] = Field(min_length=1, max_length=40)
    receipt_element_id: str = Field(pattern=NAME)
    receipt_prefix: str = Field(pattern=r"^[A-Z][A-Z0-9-]{1,23}-$")

    @model_validator(mode="after")
    def validate_capability(self) -> "Capability":
        if self.permission_verified_on > utcnow().date() or self.expires_at.date() < self.permission_verified_on:
            raise ValueError("Permission date must reflect a reviewed, time-bounded tenant record")
        if Scope.MOCK in self.operations or (self.operations & WRITES and Scope.LIVE_PREPARE not in self.operations):
            raise ValueError("Live write permissions require the distinct live preparation permission")
        urls = (self.listing_url, self.form_url, self.submit_url)
        for url in urls:
            part = urlsplit(url)
            if (sanitize(url) != url or part.hostname not in self.domains or part.hostname == MOCK_HOST
                    or part.hostname in HOSTS or official(url)):
                raise ValueError("Tenant adapter requires exact same-origin, canonical custom URLs. Hosted ATS forms are not enrolled here")
        fields = {item.name: item for item in self.controls}
        if (len(fields) != len(self.controls) or sum(item.kind == "file" for item in self.controls) != 1
                or fields.get("job_id") != Binding(name="job_id", kind="hidden", static_value=self.job_id)):
            raise ValueError("Contract requires independent job identity, unique fields and one registered résumé control")
        if not any(req.required for req in self.requirements):
            raise ValueError("The tenant record must include at least one confirmed hard requirement")
        return self

    @property
    def job_key(self) -> str:
        return f"tenant-static:{self.domains[0]}:{self.job_id}"

    def digest(self) -> str:
        import json

        metadata = self.model_dump(mode="json", exclude={"operations"})
        metadata["operations"] = sorted(self.operations)
        return sha256(json.dumps(metadata, sort_keys=True).encode())

    def check(self, operation: Scope) -> None:
        if self.expires_at <= utcnow() or operation not in self.operations:
            raise LiveBlocked("Tenant permission is absent, expired or does not cover this operation")


class OwnerPolicy(Model):
    batch: UUID
    destinations: frozenset[str] = Field(min_length=1, max_length=100)
    roles: frozenset[Role] = Field(min_length=1)
    candidate_revision: int = Field(ge=1)
    resumes: frozenset[UUID] = Field(min_length=1)
    categories: frozenset[Category] = Field(min_length=1)
    minimum_score: float = Field(ge=0, le=100, allow_inf_nan=False)
    max_count: int = Field(ge=1, le=100)
    expires_at: AwareDatetime
    allow_data_transfer: Literal[True]
    allow_submission: Literal[True]

    @model_validator(mode="after")
    def validate_policy(self) -> "OwnerPolicy":
        if any(sanitize(url) != url or urlsplit(url).hostname == MOCK_HOST for url in self.destinations):
            raise ValueError("Live owner authorization requires exact live HTTPS destinations")
        return self


class WireControl(Model):
    name: str
    kind: str
    label: str
    required: bool
    constant: str = ""
    attributes: dict[str, str] = Field(default_factory=dict)


class TenantForm(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.forms: list[dict[str, str]] = []
        self.active = False
        self.raw: list[tuple[str, dict[str, str]]] = []
        self.labels: dict[str, str] = {}
        self.label: str | None = None
        self.caption: list[str] = []
        self.unsafe = False
        self.title: list[str] = []
        self.h1 = False
        self.jobs: list[str] = []
        self.buttons = 0
        self.textarea = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value or "" for name, value in attrs}
        if tag in {"script", "iframe", "object", "embed", "base", "template"} or any(k.startswith("on") for k in values):
            self.unsafe = True
        if "hidden" in values or values.get("aria-hidden") == "true" or (tag == "fieldset" and "disabled" in values):
            self.unsafe = True
        if tag == "meta" and values.get("http-equiv", "").casefold() == "refresh":
            self.unsafe = True
        if tag == "h1":
            self.h1 = True
        if "data-job-id" in values:
            self.jobs.append(values["data-job-id"])
        if tag == "form":
            self.forms.append(values)
            self.active = True
        if tag == "label" and self.active:
            self.label = values.get("for") or ""
            self.caption = []
        if "form" in values or any(name in values for name in ("formaction", "formmethod", "formtarget", "formnovalidate")):
            self.unsafe = True
        if tag in {"input", "textarea", "select", "button"}:
            if not self.active:
                self.unsafe = True
                return
            if tag == "button" or (tag == "input" and values.get("type") == "submit"):
                self.buttons += 1
                if values.get("type", "submit") != "submit" or values.get("name"):
                    self.unsafe = True
                return
            self.raw.append((tag, values))
            if tag == "textarea":
                self.textarea = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self.active = False
        if tag == "h1":
            self.h1 = False
        if tag == "textarea":
            self.textarea = False
        if tag == "label" and self.label is not None:
            if self.label in self.labels:
                self.unsafe = True
            self.labels[self.label] = " ".join("".join(self.caption).split())
            self.label = None

    def handle_data(self, data: str) -> None:
        if self.textarea and data.strip():
            self.unsafe = True
        if self.label is not None:
            self.caption.append(data)
        if self.h1:
            self.title.append(data)

    def controls(self, result: HTTPResult, cap: Capability) -> tuple[WireControl, ...]:
        if result.status != 200 or result.media not in {"text/html", "application/xhtml+xml"} or not result.body:
            raise LiveBlocked(f"Tenant form unavailable on its registered endpoint (HTTP {result.status})")
        try:
            self.feed(result.body.decode("utf-8"))
            self.close()
        except (UnicodeError, ValueError) as exc:
            raise LiveBlocked("Tenant form response could not be safely parsed") from exc
        if (self.unsafe or self.active or len(self.forms) != 1 or self.buttons != 1 or self.jobs != [cap.job_id]
                or " ".join("".join(self.title).split()) != cap.title):
            raise LiveBlocked("Tenant form identity, active content, navigation or submit control differs from the reviewed contract")
        form = self.forms[0]
        if (form.get("method", "").casefold() != "post" or form.get("enctype", "").casefold() != "multipart/form-data"
                or "novalidate" in form or form.get("target", "_self") != "_self"
                or urljoin(cap.form_url, form.get("action", "")) != cap.submit_url):
            raise LiveBlocked("Tenant form would transfer data to a different destination or input contract")
        expected = {item.name: item for item in cap.controls}
        controls = []
        forbidden = {"readonly", "disabled", "hidden", "multiple", "pattern", "autofocus", "list", "dirname"}
        for tag, attrs in self.raw:
            name = attrs.get("name", "")
            binding = expected.pop(name, None)
            kind = attrs.get("type", "text").casefold() if tag == "input" else tag
            label = self.labels.get(attrs.get("id", ""), attrs.get("aria-label", ""))
            bad_identity = (binding is None or binding.kind != kind or binding.label != label or forbidden & attrs.keys()
                            or attrs.get("style") or attrs.get("aria-disabled") == "true")
            if bad_identity or binding is None or (kind == "hidden" and attrs.get("value") != binding.static_value):
                raise LiveBlocked("A tenant form control differs from the reviewed schema")
            if kind != "hidden" and attrs.get("value"):
                raise LiveBlocked("A prefilled applicant value requires manual review")
            if kind == "file" and attrs.get("accept", ".pdf").casefold() not in {".pdf", "application/pdf", ".pdf,application/pdf"}:
                raise LiveBlocked("Tenant file control must accept the reviewed PDF type")
            controls.append(WireControl(name=name, kind=kind, label=label, required="required" in attrs,
                                        constant=binding.static_value or "", attributes={key: attrs[key] for key in ("min", "max", "maxlength", "minlength", "step") if key in attrs}))
        if expected:
            raise LiveBlocked("Expected applicant controls disappeared from the tenant form")
        return tuple(controls)


class Confirmation(HTMLParser):
    def __init__(self, cap: Capability):
        super().__init__(convert_charrefs=True)
        self.cap = cap
        self.current = False
        self.matches = 0
        self.words: list[str] = []
        self.unsupported = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        fields = dict(attrs)
        if tag in {"script", "template", "iframe", "object"} or "hidden" in fields or fields.get("aria-hidden") == "true":
            self.unsupported = True
        if tag == "output" and fields.get("id") == self.cap.receipt_element_id and fields.get("data-job-id") == self.cap.job_id:
            self.current = True
            self.matches += 1

    def handle_endtag(self, tag: str) -> None:
        if tag == "output":
            self.current = False

    def handle_data(self, data: str) -> None:
        if self.current:
            self.words.append(data)

    def reference(self, result: HTTPResult) -> str | None:
        if result.status not in {200, 201} or result.media not in {"text/html", "application/xhtml+xml"}:
            return None
        try:
            self.feed(result.body.decode("utf-8"))
            self.close()
        except (ValueError, UnicodeError):
            return None
        value = "".join(self.words).strip()
        return value if self.matches == 1 and not self.current and not self.unsupported and re.fullmatch(re.escape(self.cap.receipt_prefix) + r"[A-Z0-9]{8,40}", value) else None
