"""Permission-scoped preparation and one-request submission for a verified tenant contract."""

import re
from collections.abc import Callable
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Protocol
from uuid import uuid4

from .adapters import plain_html
from .candidate import match_job, select_resume
from .classification import Resolver
from .live_contract import Capability, Confirmation, LiveBlocked, Scope, TenantForm, WireControl, WRITES
from .live_ledger import Evidence, FINAL, LiveLedger, Manifest
from .models import Availability, Job, State, Weights
from .perception import Control, REVIEW_WORDS
from .resolver import HTTPResult, request_public
from .security import RemoteUnavailable, UnsafeURL, sha256


class Transport(Protocol):
    def __call__(self, method: str, source: str, *, body: bytes | None = None, media: str | None = None) -> HTTPResult: ...


class NeedsReview(LiveBlocked):
    pass


class Ineligible(LiveBlocked):
    pass


class Closed(LiveBlocked):
    pass


def _value_valid(field: WireControl, value: str) -> bool:
    if not value or len(value) > 4000 or any(ord(char) < 32 and char not in "\r\n\t" for char in value):
        return False
    if field.kind != "textarea" and any(char in value for char in "\r\n\t"):
        return False
    allowed = {"maxlength", "minlength"}
    if field.kind in {"number", "date"}:
        allowed |= {"min", "max", "step"}
    if set(field.attributes) - allowed:
        return False
    try:
        if len(value) > int(field.attributes.get("maxlength", "4000")) or len(value) < int(field.attributes.get("minlength", "0")):
            return False
        if field.kind == "number":
            number = Decimal(value)
            if not number.is_finite() or abs(number) > 10**12:
                return False
            lower = Decimal(field.attributes["min"]) if "min" in field.attributes else None
            upper = Decimal(field.attributes["max"]) if "max" in field.attributes else None
            step = field.attributes.get("step", "1")
            if (lower is not None and (not lower.is_finite() or number < lower)) or (upper is not None and (not upper.is_finite() or number > upper)):
                return False
            return step == "any" or Decimal(step) > 0 and (number - (lower or 0)) % Decimal(step) == 0
        if field.kind == "date":
            day = date.fromisoformat(value)
            if day.isoformat() != value or field.attributes.get("step", "1") not in {"1", "any"}:
                return False
            return ("min" not in field.attributes or day >= date.fromisoformat(field.attributes["min"])) and (
                "max" not in field.attributes or day <= date.fromisoformat(field.attributes["max"]))
        if field.kind == "email":
            return bool(re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value))
        if field.kind == "url":
            from .resolver import sanitize

            return sanitize(value) == value
        return True
    except (ArithmeticError, InvalidOperation, ValueError):
        return False


def multipart(manifest: Manifest, document: bytes) -> tuple[bytes, str]:
    boundary = f"Hermes-{uuid4().hex}"
    items = []
    for name, value in (*manifest.static_fields, *((answer.name, answer.value) for answer in manifest.answers)):
        wire = value.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
        items.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{wire}\r\n'.encode("utf-8"))
    items.append((f'--{boundary}\r\nContent-Disposition: form-data; name="{manifest.upload_field}"; filename="resume.pdf"\r\n'
                  "Content-Type: application/pdf\r\n\r\n").encode() + document + b"\r\n")
    items.append(f"--{boundary}--\r\n".encode())
    return b"".join(items), f"multipart/form-data; boundary={boundary}"


class LiveEngine:
    def __init__(self, ledger: LiveLedger, transport: Transport = request_public, fault: Callable[[str], None] | None = None):
        self.ledger, self.transport, self.fault = ledger, transport, fault

    def _checkpoint(self, name: str) -> None:
        if self.fault:
            self.fault(name)

    def _snapshot(self, cap: Capability) -> tuple[Manifest, bytes]:
        cap.check(Scope.LIVE_PREPARE)
        if self.ledger.store.stopped():
            raise LiveBlocked("Emergency stop is active")
        profile = self.ledger.store.profile(synthetic=False)
        if profile.synthetic or not profile.revision:
            raise NeedsReview("Set up and review the owner profile before live preparation")
        if not {"name", "email"} <= profile.general_facts().keys():
            raise NeedsReview("Verified owner name and email are required")
        resume = select_resume(profile, cap.role)
        if not resume:
            raise NeedsReview("Register a reviewed owner résumé for the tenant role")
        # In-progress preparation issues only credentialless GETs. The applicant data stays local.
        listing = self.transport("GET", cap.listing_url)
        if listing.status in {404, 410}:
            raise Closed("Tenant listing is unavailable or expired")
        if listing.status in {408, 429, 500, 502, 503, 504}:
            raise RemoteUnavailable("Tenant listing temporarily unavailable")
        if listing.status != 200 or not listing.body or listing.media not in {"text/html", "application/xhtml+xml"}:
            raise LiveBlocked("Tenant listing needs manual review or authentication")
        from .resolver import Links

        # Attribute matching is structural and uses the independent, operator-reviewed posting ID.
        class Posting(Links):
            open = False
            closed = False

            def handle_starttag(self, tag, attrs):
                super().handle_starttag(tag, attrs)
                details = dict(attrs)
                if details.get("data-job-id") == cap.job_id:
                    self.open |= details.get("data-job-status") == "open"
                    self.closed |= details.get("data-job-status") == "closed"

        posting = Posting()
        posting.feed(listing.body.decode("utf-8", errors="replace"))
        if posting.closed:
            raise Closed("Tenant reports the job closed")
        if not posting.open:
            raise LiveBlocked("Opening status could not be established on the tenant listing")
        job = Job(platform="tenant-static", key=cap.job_key, url=cap.listing_url, employer=cap.employer, role=cap.title,
                  category=cap.role, description=plain_html(listing.body.decode("utf-8", errors="replace")),
                  availability=Availability.ACTIVE, requirements=cap.requirements, apply_url=cap.form_url)
        match = match_job(job, profile, Weights())
        if match.hard_failures:
            raise Ineligible("Verified facts fail a tenant hard requirement")
        if match.hard_unknown:
            raise NeedsReview("A tenant hard requirement needs a verified candidate fact")
        fetched = listing if cap.listing_url == cap.form_url else self.transport("GET", cap.form_url)
        if fetched.status in {408, 429, 500, 502, 503, 504}:
            raise RemoteUnavailable("Tenant application form temporarily unavailable")
        controls = TenantForm().controls(fetched, cap)
        form_review_text = plain_html(fetched.body.decode("utf-8"))
        if REVIEW_WORDS.search(form_review_text):
            raise NeedsReview("Sensitive tenant form terms require a manual handoff")
        resolver = Resolver(profile, job, semantic=False)
        answers, static = [], []
        upload = ""
        for item in controls:
            if item.kind == "hidden":
                static.append((item.name, item.constant))
                continue
            field = Control(id=item.name, name=item.name, label=item.label, kind=item.kind, required=item.required,
                            visible=True, enabled=True, locator_strategy="tenant-contract", sensitivity="review" if REVIEW_WORDS.search(item.label) else "personal")
            resolution = resolver.resolve(field)
            if item.kind == "file" and resolution.key == "resume":
                upload = item.name
            elif resolution.answer and _value_valid(item, resolution.answer.value):
                answers.append(resolution.answer)
            elif item.required or field.sensitivity == "review":
                raise NeedsReview(f"Required or sensitive tenant field needs review ({item.name})")
        if not upload:
            raise NeedsReview("A reviewed résumé upload control could not be resolved")
        document = self.ledger.store.asset(resume)
        if sha256(document) != resume.sha256:
            raise LiveBlocked("Registered résumé checksum changed")
        form_digest = sha256(fetched.body)
        return Manifest(capability_id=cap.id, capability_digest=cap.digest(), job=job, match=match, form_url=cap.form_url,
                        destination=cap.submit_url, form_digest=form_digest, form_review_text=form_review_text, profile_revision=profile.revision,
                        resume_id=resume.id, resume_sha256=resume.sha256, upload_field=upload, answers=tuple(answers), static_fields=tuple(static)), document

    def run(self, *, batch: str | None = None, app: str | None = None, submit: bool = False) -> list[dict]:
        with self.ledger.store.worker():
            self.ledger.recover()
            selected = self.ledger.list(batch, app)
            if not selected:
                raise LiveBlocked("Choose an existing live batch or application")
            for row in selected:
                if self.ledger.store.stopped():
                    break
                if row["state"] in FINAL:
                    continue
                self._process(row["id"], submit)
            return [self.ledger.report(row["id"]) for row in selected]

    def _process(self, app: str, submit: bool) -> None:
        attempt = None
        try:
            row, cap = self.ledger.context(app)
            if submit:
                if row["scope"] not in WRITES or row["state"] != State.APPROVAL_REQUIRED:
                    return  # A blocked or unresolved application must not delay its batch peers.
                cap.check(Scope(row["scope"]))
            manifest, document = self._snapshot(cap)
            if not submit or row["manifest"] != manifest.digest():
                self.ledger.save(app, manifest)
                return
            body, media = multipart(manifest, document)
            self._checkpoint("before-admission")
            attempt = self.ledger.admit(app, manifest)
            self._checkpoint("after-admission")
            result = self.transport("POST", manifest.destination, body=body, media=media)
            self._checkpoint("after-response")
            reference = Confirmation(cap).reference(result)
            evidence = Evidence(job_key=cap.job_key, destination=manifest.destination, http_status=result.status,
                                response_sha256=sha256(result.body), reference=reference)
            self.ledger.finalize(app, attempt, evidence, ambiguous=bool(result.status >= 500 or result.location))
        except NeedsReview as exc:
            self.ledger.fail(app, State.HUMAN_INPUT_REQUIRED, str(exc))
        except Ineligible as exc:
            self.ledger.fail(app, State.INELIGIBLE, str(exc))
        except Closed as exc:
            self.ledger.fail(app, State.CLOSED, str(exc))
        except (UnsafeURL, LiveBlocked) as exc:
            if attempt:
                self.ledger.finalize(app, attempt, None, ambiguous=True)
            elif submit and "No current owner grant" in str(exc):
                self.ledger.fail(app, State.APPROVAL_REQUIRED, str(exc))
            else:
                self.ledger.fail(app, State.BLOCKED, str(exc))
        except (RemoteUnavailable, OSError):
            if attempt:
                self.ledger.finalize(app, attempt, None, ambiguous=True)
            else:
                self.ledger.fail(app, State.FAILED_RETRYABLE, "tenant-read-temporarily-unavailable")
