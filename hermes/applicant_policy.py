"""Typed browser permission, prepared actions and an exact native submission contract."""

import json
from datetime import date
from enum import StrEnum
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from .complex_forms import FormSection
from .generic_operator import FillAction
from .models import AnswerUsed, Model, Role, utcnow
from .perception import Control
from .portal_catalog import recognize
from .resolver import official, sanitize
from .security import MOCK_HOST, sha256


class Level(StrEnum):
    L0 = "L0"
    L1 = "L1"
    L2 = "L2"
    L3 = "L3"


class BrowserBlocked(RuntimeError):
    pass


class BrowserIntervention(BrowserBlocked):
    pass


class BrowserPermission(Model):
    id: str = Field(pattern=r"^[a-z][a-z0-9-]{0,49}$")
    employer: str = Field(min_length=1, max_length=160)
    job_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")
    role: Role
    posting_url: str
    entry_url: str
    approved_reads: tuple[str, ...] = Field(min_length=1, max_length=40)
    permission_reference: str = Field(min_length=5, max_length=400)
    reviewed_on: date
    expires_at: AwareDatetime
    operations: frozenset[Literal["inspect", "fill", "submit", "session", "auth"]] = Field(min_length=1)
    review_id: str = Field(default="", pattern=r"^(|[A-Za-z][A-Za-z0-9_-]{0,79})$")
    receipt_id: str = Field(default="", pattern=r"^(|[A-Za-z][A-Za-z0-9_-]{0,79})$")
    receipt_prefix: str = Field(default="", pattern=r"^(|[A-Z][A-Z0-9-]{2,30}-)$")
    cookie_names: tuple[str, ...] = Field(default=(), max_length=8)
    auth_reads: tuple[str, ...] = Field(default=(), max_length=8)
    session_minutes: int = Field(default=20, ge=1, le=60)

    @model_validator(mode="after")
    def check_contract(self) -> "BrowserPermission":
        if self.reviewed_on > utcnow().date() or self.expires_at.date() < self.reviewed_on:
            raise ValueError("Browser permission requires a credible dated record and expiry")
        origin = urlsplit(self.entry_url).hostname
        for url in (self.posting_url, self.entry_url, *self.approved_reads, *self.auth_reads):
            if sanitize(url) != url or urlsplit(url).hostname != origin or origin == MOCK_HOST:
                raise ValueError("Applicant workspaces allow only reviewed exact HTTPS URLs on one non-mock origin")
        if self.entry_url not in self.approved_reads or set(self.auth_reads) - set(self.approved_reads):
            raise ValueError("Entry and authentication URLs must belong to the approved read set")
        if "inspect" not in self.operations or ("submit" in self.operations and ("fill" not in self.operations or not self.receipt_id or not self.receipt_prefix)):
            raise ValueError("Inspection is required. Native submit also requires fill and a reviewed confirmation marker")
        if (self.auth_reads or "auth" in self.operations) and ("auth" not in self.operations or "session" not in self.operations or not self.auth_reads):
            raise ValueError("Interactive authentication requires explicit session permission and exact owner navigation URLs")
        import re

        if any(not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,64}", name) for name in self.cookie_names):
            raise ValueError("Invalid session cookie name")
        if self.cookie_names and "session" not in self.operations:
            raise ValueError("Session cookies require explicit session permission")
        posting = official(self.posting_url)
        if posting and posting[1].rsplit(":", 1)[-1] != self.job_id.lower():
            raise ValueError("Browser permission posting does not match its official job identifier")
        identity = recognize(self.posting_url).identity
        if not posting and identity and identity.rsplit(":", 1)[-1].rsplit("/", 1)[-1].casefold() != self.job_id.casefold():
            raise ValueError("Browser permission posting does not match the recognized job identifier")
        return self

    @property
    def origin(self) -> str:
        return "https://" + (urlsplit(self.entry_url).hostname or "")

    @property
    def key(self) -> str:
        match = official(self.posting_url)
        return match[1] if match else recognize(self.posting_url).identity or f"tenant-static:{urlsplit(self.posting_url).hostname}:{self.job_id}"

    def check(self, operation: str) -> None:
        if not self.current or operation not in self.operations:
            raise BrowserBlocked("Current destination permission does not cover this browser operation")

    @property
    def current(self) -> bool:
        return self.expires_at > utcnow()

    def digest(self) -> str:
        payload = self.model_dump(mode="json", exclude={"operations"})
        payload["operations"] = sorted(self.operations)
        return sha256(json.dumps(payload, sort_keys=True).encode())


class FieldPlan(Model):
    field: Control
    action: FillAction
    answer: AnswerUsed | None = None


class BrowserManifest(Model):
    permission: str
    permission_digest: str
    key: str
    page_url: str
    destination: str
    revision: int
    resume_id: UUID | None
    resume_sha256: str | None
    fields: tuple[FieldPlan, ...]
    hidden: tuple[tuple[str, str], ...]
    unresolved: tuple[str, ...]
    form_digest: str
    review_text: str
    session_bound: bool
    sections: tuple[FormSection, ...] = ()
    stages: tuple[str, ...] = ()
    association: str | None = None

    def digest(self) -> str:
        exclude = {key for key in ("sections", "stages", "association") if not getattr(self, key)}
        return sha256(self.model_dump_json(exclude=exclude).encode())
