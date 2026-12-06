import re
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterator, Literal
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import Browser, Locator, Page, Route
from pydantic import BaseModel, Field as PydanticField

from .adapters import Adapter
from .candidate import normalized_question
from .mock_portal import ORIGIN, POLICY, MockPortal, Response, mock_requirements
from .models import AnswerUsed, Availability, CandidateProfile, Category, Job, Prepared, Resume, Role, State, REVIEW_ONLY


class Intervention(RuntimeError):
    def __init__(self, state: State, code: str, question: str | None = None):
        super().__init__(code)
        self.state = state
        self.code = code
        self.question = question


class Field(BaseModel):
    name: str
    label: str
    kind: str
    required: bool
    options: tuple[tuple[str, str], ...] = ()
    constraints: tuple[tuple[str, str], ...]


class Action(BaseModel):
    kind: Literal["fill", "select", "check", "uncheck", "upload"]
    name: str = PydanticField(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,79}$")
    value: str = PydanticField(default="", max_length=4000)


@dataclass(frozen=True)
class FieldAction:
    action: Action
    answer: AnswerUsed | None = None


FACT_FIELDS = {
    "full name": ("name", Category.FACTUAL), "first name": ("name.first", Category.FACTUAL),
    "email address": ("email", Category.FACTUAL), "phone number": ("phone", Category.FACTUAL),
    "earliest start date": ("availability.start", Category.AVAILABILITY),
}


def choose(field: Field, candidate: CandidateProfile, job: Job) -> FieldAction | None:
    label = normalized_question(field.label)
    if field.kind == "file" and label in {"résumé", "resume"}:
        return FieldAction(Action(kind="upload", name=field.name))
    if field.kind not in {"text", "email", "tel", "url", "date", "number", "textarea", "select", "checkbox"}:
        return None
    if re.search(r"\b(certify|attest|perjury|consent|gender|race|ethnicity|demographic|disability)\b", label):
        return None
    if label in FACT_FIELDS:
        key, category = FACT_FIELDS[label]
        fact = candidate.general_facts().get(key)
        if fact is None or not isinstance(fact.value, str) or not fact.value or fact.sensitivity == "sensitive":
            return None
        answer = AnswerUsed(name=field.name, question=field.label, value=fact.value, category=category, facts=(fact.id,))
    else:
        valid = {fact.id for fact in candidate.facts if fact.current()}
        scoped = []
        for entry in candidate.answers:
            labels = (entry.question, *entry.equivalents) if entry.reuse == "reviewed-equivalents" else (entry.question,)
            if (entry.category not in REVIEW_ONLY and entry.sensitivity != "sensitive"
                    and (entry.scope is None or entry.scope == job.key) and set(entry.facts) <= valid
                    and label in {normalized_question(item) for item in labels}):
                scoped.append(entry)
        if len(scoped) != 1:
            return None
        verified = scoped[0]
        answer = AnswerUsed(name=field.name, question=field.label, value=verified.answer,
                            category=verified.category, facts=verified.facts, answer_id=verified.id)

    if field.kind == "select":
        options = [value for label, value in field.options if normalized_question(label) == normalized_question(answer.value) and value]
        if len(options) != 1:
            return None
        action = Action(kind="select", name=field.name, value=options[0])
    elif field.kind == "checkbox":
        value = answer.value.casefold()
        if value not in {"yes", "no"}:
            return None
        action = Action(kind="check" if value == "yes" else "uncheck", name=field.name)
    else:
        action = Action(kind="fill", name=field.name, value=answer.value)
    wire_value = None if action.kind == "uncheck" else "on" if action.kind == "check" else action.value
    return FieldAction(action, answer.model_copy(update={"submitted_value": wire_value}))


@contextmanager
def mock_session(browser: Browser, portal: MockPortal, storage_state: Any = None) -> Iterator[Page]:
    context = browser.new_context(service_workers="block", accept_downloads=False, permissions=[], storage_state=storage_state)
    context.set_default_timeout(3500)
    context.set_default_navigation_timeout(6500)
    try:
        context.route_web_socket("**/*", lambda websocket: websocket.close())
        page = context.new_page()

        def dispatch(route: Route) -> None:
            request = route.request
            parsed = urlsplit(request.url)
            if (f"{parsed.scheme}://{parsed.netloc}" != ORIGIN or parsed.query or parsed.fragment
                    or request.resource_type != "document"
                    or (request.frame != page.main_frame and not portal.frame_allowed(parsed.path))):
                route.abort()
                return
            if request.method == "GET":
                target = request.url
                for _ in range(4):
                    response = portal.get(urlsplit(target).path)
                    if not response.location:
                        break
                    target = urljoin(target, response.location)
                    resolved = urlsplit(target)
                    if (f"{resolved.scheme}://{resolved.netloc}" != ORIGIN or resolved.query or resolved.fragment
                            or resolved.path != portal.path + "/listing"):
                        response = Response(status=403, body="<h1>Redirect blocked</h1>")
                        break
                else:
                    response = Response(status=403, body="<h1>Redirect limit reached</h1>")
            elif request.method == "POST":
                response = portal.post(parsed.path, request.headers.get("content-type", ""), request.post_data_buffer or b"")
            else:
                route.abort()
                return
            policy = POLICY.replace("frame-ancestors 'none'", "frame-src 'self'; frame-ancestors 'self'") if portal.frame_allowed(portal.path + "/frame") else POLICY
            route.fulfill(status=response.status, headers={"Content-Security-Policy": policy,
                                                           "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"},
                          content_type="text/html; charset=utf-8", body=response.body)

        context.route("**/*", dispatch)
        yield page
    finally:
        context.close()


class BrowserOperator:
    def __init__(self, page: Page, adapter: Adapter, portal: MockPortal):
        self.page = page
        self.adapter = adapter
        self.portal = portal

    def extract(self, url: str) -> Job:
        response = self.page.goto(url, wait_until="domcontentloaded")
        if not response or response.status != 200:
            raise Intervention(State.BLOCKED if response and response.status == 403 else State.UNSUPPORTED, "mock-listing-unavailable")
        listing = self.page.locator("article[data-availability]")
        availability = Availability(listing.get_attribute("data-availability") or Availability.UNKNOWN)
        return Job(platform=self.adapter.platform, key=self.portal.job_key, url=url,
                   employer=listing.locator("#employer").inner_text(), role=listing.get_by_role("heading", level=1).inner_text(),
                   description=listing.locator(self.adapter.story).inner_text(), category=Role.SOFTWARE,
                   availability=availability, requirements=mock_requirements(self.portal.scenario))

    def enter(self) -> Locator:
        link = self.page.get_by_role("link", name=self.adapter.apply_button, exact=True)
        target = self.portal.path + "/application"
        if link.count() != 1 or link.get_attribute("href") != target:
            raise Intervention(State.BLOCKED, "unexpected-apply-target")
        link.click()
        challenge = self.page.locator("[data-challenge]")
        if challenge.count():
            code = challenge.get_attribute("data-challenge")
            raise Intervention(State.AUTHENTICATION_REQUIRED if code == "mfa" else State.BLOCKED,
                               "mfa-intervention" if code == "mfa" else "captcha-intervention")
        form = self.page.locator(self.adapter.form)
        if (self.page.url != ORIGIN + target or form.count() != 1 or form.get_attribute("method") != "post"
                or form.get_attribute("action") != self.portal.path + "/submit"
                or form.get_attribute("enctype") != "multipart/form-data"):
            raise Intervention(State.BLOCKED, "unexpected-form-target")
        return form

    def fields(self, form: Locator) -> Iterator[tuple[Field, Locator]]:
        for control in form.locator("input, textarea, select").all():
            if not control.is_visible() or control.is_disabled():
                continue
            element_id = control.get_attribute("id") or ""
            name = control.get_attribute("name") or ""
            if (not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,79}", element_id)
                    or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,79}", name)
                    or form.locator(f'[name="{name}"]').count() != 1):
                raise Intervention(State.HUMAN_INPUT_REQUIRED, "unrecognized-control-identity")
            labels = form.locator(f'label[for="{element_id}"]')
            label = labels.inner_text() if labels.count() == 1 else (control.get_attribute("aria-label") or "")
            kind = control.get_attribute("type") or "text"
            if control.locator("xpath=self::select").count():
                kind = "select"
            elif control.locator("xpath=self::textarea").count():
                kind = "textarea"
            options = tuple((item.inner_text(), item.get_attribute("value") or "")
                            for item in control.locator("option:not(:disabled)").all())
            constraints = tuple((key, value) for key in ("pattern", "min", "max", "minlength", "maxlength", "accept", "multiple", "readonly")
                                if (value := control.get_attribute(key)) is not None)
            yield Field(name=name, label=label, kind=kind, required=control.get_attribute("required") is not None
                        or control.get_attribute("aria-required") == "true", options=options, constraints=constraints), control

    def prepare(self, form: Locator, job: Job, candidate: CandidateProfile, resume: Resume, document: bytes) -> Prepared:
        seen: dict[str, Field] = {}
        answers = []
        upload = False
        for _ in range(5):
            for field, control in self.fields(form):
                if field.name in seen:
                    if field != seen[field.name]:
                        raise Intervention(State.HUMAN_INPUT_REQUIRED, "field-changed-during-workflow")
                    continue
                seen[field.name] = field
                selected = choose(field, candidate, job)
                if selected is None:
                    if field.required:
                        raise Intervention(State.HUMAN_INPUT_REQUIRED, "mandatory-field-needs-review", field.label)
                    continue
                action = selected.action
                if action.kind == "upload":
                    control.set_input_files({"name": "resume.pdf", "mimeType": "application/pdf", "buffer": document})
                    upload = True
                elif action.kind == "select":
                    control.select_option(value=action.value)
                elif action.kind in {"check", "uncheck"}:
                    control.set_checked(action.kind == "check")
                else:
                    control.fill(action.value)
                if selected.answer:
                    answers.append(selected.answer)
            advance = form.get_by_role("button", name="Continue", exact=True)
            if advance.count() == 1 and advance.is_visible():
                if advance.get_attribute("type") != "button":
                    raise Intervention(State.BLOCKED, "unsafe-advance-control")
                advance.click()
                continue
            if not upload or form.locator(":invalid:visible").count():
                raise Intervention(State.HUMAN_INPUT_REQUIRED, "form-validation-failed")
            if not self.submit_button(form).is_visible():
                raise Intervention(State.BLOCKED, "submission-control-hidden")
            return Prepared(job_key=job.key, profile_revision=candidate.revision, resume=resume,
                            fields=tuple(field.model_dump_json() for field in seen.values()), answers=tuple(answers))
        raise Intervention(State.BLOCKED, "form-step-limit")

    def submit_button(self, form: Locator) -> Locator:
        button = form.get_by_role("button", name=self.adapter.submit_button, exact=True)
        if (button.count() != 1 or button.get_attribute("type") != "submit"
                or any(button.get_attribute(name) is not None for name in ("formaction", "formmethod", "formtarget"))):
            raise Intervention(State.BLOCKED, "unexpected-submission-control")
        return button

    def submit(self, form: Locator, attempt: str) -> str | None:
        self.portal.attempt = attempt
        try:
            self.submit_button(form).click()
            if self.page.url != ORIGIN + self.portal.path + "/submit":
                return None
            marker = self.page.get_by_role("heading", name=self.adapter.confirmation, exact=True)
            reference = self.page.locator("output#reference")
            if marker.count() == 1 and reference.count() == 1:
                value = reference.inner_text()
                if re.fullmatch(r"HERMES-[A-F0-9]{32}", value):
                    return value
            return None
        finally:
            self.portal.attempt = None
