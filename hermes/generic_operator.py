import re
from collections.abc import Callable
from time import monotonic
from typing import Literal
from urllib.parse import urlsplit

from playwright.sync_api import Error as BrowserError, Frame, Locator, Page
from pydantic import Field

from .adapters import Adapter
from .browser import BrowserOperator, Intervention
from .candidate import normalized_question
from .classification import Resolution, Resolver
from .fixtures_m4 import GenericFixture
from .mock_portal import ORIGIN
from .models import AnswerUsed, CandidateProfile, Job, Model, Prepared, Resume, State, SubmissionScope
from .perception import Control, control_locator, discover, state_key, visible_errors
from .provider import ClassifierProvider


ADVANCE = re.compile(r"^(Continue|Next|Review application|Review answers)$", re.I)


class BrowserLimits(Model):
    passes: int = Field(default=12, ge=2, le=30)
    transitions: int = Field(default=5, ge=1, le=10)
    stale_retries: int = Field(default=2, ge=0, le=4)
    seconds: float = Field(default=25, gt=0, le=120, allow_inf_nan=False)


class FillAction(Model):
    field_id: str
    action: Literal["fill", "upload", "select", "radio", "check", "uncheck", "combobox"]
    values: tuple[str, ...] = Field(max_length=40)


def plan(field: Control, resolution: Resolution) -> FillAction | None:
    if resolution.key == "resume" and field.kind == "file":
        return FillAction(field_id=field.id, action="upload", values=("resume.pdf",))
    if resolution.answer is None:
        return None
    answer = resolution.answer
    values = answer.submitted_values or (answer.value,)
    if any(len(value) > 4000 for value in values):
        return None
    if field.kind in {"select", "radio", "combobox"}:
        selected = []
        for value in values:
            found = [option.value for option in field.options if option.enabled and option.value
                     and normalized_question(option.label) == normalized_question(value)]
            if len(found) != 1:
                return None
            selected.append(found[0])
        if len(selected) > 1 and (field.kind != "select" or "multiple" not in field.constraints):
            return None
        action: Literal["select", "radio", "combobox"] = "select" if field.kind == "select" else "radio" if field.kind == "radio" else "combobox"
        return FillAction(field_id=field.id, action=action, values=tuple(selected))
    if len(values) != 1:
        return None
    if field.kind == "checkbox":
        if answer.value.casefold() not in {"yes", "no"}:
            return None
        return FillAction(field_id=field.id, action="check" if answer.value.casefold() == "yes" else "uncheck",
                          values=("on",) if answer.value.casefold() == "yes" else ())
    limit = field.constraints.get("maxlength", "")
    if limit.isdecimal() and len(values[0].encode("utf-16-le")) // 2 > int(limit):
        return None
    return FillAction(field_id=field.id, action="fill", values=values)


Observed = Callable[[Control, Resolution, bool], None]
Challenge = Callable[[Page, str], bool]


class GenericOperator(BrowserOperator):
    def __init__(self, page: Page, adapter: Adapter, portal: GenericFixture, *, semantic: bool = False,
                 provider: ClassifierProvider | None = None, limits: BrowserLimits | None = None,
                 observed: Observed | None = None, challenge: Challenge | None = None):
        super().__init__(page, adapter, portal)
        self.fixture = portal
        self.semantic, self.provider, self.observed, self.challenge = semantic, provider, observed, challenge
        self.limits = limits or BrowserLimits()
        self.guard: Page | Frame = page
        self.prepared: Prepared | None = None
        self.final_snapshot: tuple[str, ...] = ()

    def enter(self) -> Locator:
        target = self.portal.path + "/application"
        link = self.page.get_by_role("link", name=self.adapter.apply_button, exact=True)
        if link.count() != 1 or link.get_attribute("href") != target:
            raise Intervention(State.BLOCKED, "unexpected-apply-target")
        link.click()
        self.page.wait_for_load_state("load")
        challenge = self.page.locator("[data-challenge]")
        if challenge.count():
            kind = challenge.get_attribute("data-challenge") or "login"
            if self.challenge and self.challenge(self.page, kind) and self.fixture.session_active:
                self.page.goto(ORIGIN + target, wait_until="load")
            else:
                raise Intervention(State.AUTHENTICATION_REQUIRED if kind in {"login", "mfa"} else State.BLOCKED,
                                   f"{kind}-intervention", f"Complete the {kind} challenge in an interactive session.")
        frames = self.page.locator("iframe")
        if frames.count():
            permitted = self.portal.path + "/frame"
            if frames.count() != 1 or frames.get_attribute("src") != permitted or not self.portal.frame_allowed(permitted):
                raise Intervention(State.BLOCKED, "unapproved-iframe")
            frame = next((frame for frame in self.page.frames if frame.url == ORIGIN + permitted), None)
            if frame is None:
                raise Intervention(State.BLOCKED, "iframe-navigation-unresolved")
            self.guard = frame
        form = self.guard.locator("form")
        self._check_form(form)
        return form

    def _check_form(self, form: Locator) -> None:
        approved = {self.portal.path + suffix for suffix in ("/application", "/frame", "/owner-session")}
        url = urlsplit(self.guard.url)
        if (f"{url.scheme}://{url.netloc}" != ORIGIN or url.path not in approved or url.query or url.fragment
                or form.count() != 1 or form.get_attribute("method") != "post"
                or form.get_attribute("enctype") != "multipart/form-data"
                or form.get_attribute("action") != self.portal.path + "/submit"):
            raise Intervention(State.BLOCKED, "unexpected-form-target")

    def _discover(self, form: Locator) -> tuple[Control, ...]:
        try:
            return discover(form, self.portal.job_key)
        except ValueError as error:
            raise Intervention(State.HUMAN_INPUT_REQUIRED, "unresolved-form-structure") from error

    def prepare(self, form: Locator, job: Job, candidate: CandidateProfile, resume: Resume, document: bytes) -> Prepared:
        resolver = Resolver(candidate, job, semantic=self.semantic, provider=self.provider)
        visited: set[str] = set()
        recorded: dict[str, Control] = {}
        answers: dict[str, AnswerUsed] = {}
        step = stale = 0
        uploaded = False
        deadline = monotonic() + self.limits.seconds
        for _ in range(self.limits.passes):
            if monotonic() >= deadline or self.portal.store.stopped():
                raise Intervention(State.BLOCKED, "browser-execution-stopped-or-timed-out")
            self._check_form(form)
            controls = self._discover(form)
            signature = state_key(controls, step)
            if signature in visited:
                raise Intervention(State.HUMAN_INPUT_REQUIRED, "repeated-browser-state")
            visited.add(signature)
            changed = False
            try:
                planned: list[tuple[Control, Resolution, FillAction]] = []
                unresolved: Control | None = None
                for control in controls:
                    if control.visible or control.id not in recorded:
                        recorded[control.id] = control
                    if not control.visible or not control.enabled:
                        continue
                    resolution = resolver.resolve(control)
                    action = plan(control, resolution)
                    actionable = action is not None and control.locator_strategy == "form-control-name"
                    if self.observed:
                        self.observed(control, resolution, actionable)
                    if action is None or not actionable:
                        if control.required or control.current:
                            unresolved = unresolved or control
                        continue
                    planned.append((control, resolution, action))
                if unresolved:
                    raise Intervention(State.HUMAN_INPUT_REQUIRED, "mandatory-or-prefilled-control-needs-review", unresolved.label or unresolved.name)
                for control, resolution, action in planned:
                    if monotonic() >= deadline or self.portal.store.stopped():
                        raise Intervention(State.BLOCKED, "browser-execution-stopped-or-timed-out")
                    if control.current != action.values:
                        self._apply(form, control, action, document)
                        changed = True
                    if action.action == "upload":
                        uploaded = True
                    if resolution.answer:
                        submitted = action.values[0] if len(action.values) == 1 else None
                        answers[control.name] = resolution.answer.model_copy(update={"submitted_value": submitted,
                            "submitted_values": action.values if len(action.values) != 1 else None})
            except BrowserError:
                if stale >= self.limits.stale_retries or self.page.is_closed():
                    raise
                stale += 1
                visited.discard(signature)
                continue
            if changed:
                continue
            if visible_errors(form) or any(control.visible and control.enabled and control.error for control in controls):
                raise Intervention(State.HUMAN_INPUT_REQUIRED, "client-validation-failed", "Review the application’s field constraints.")
            advance = form.get_by_role("button", name=ADVANCE)
            visible = [button for button in advance.all() if button.is_visible()]
            if visible:
                if len(visible) != 1 or step >= self.limits.transitions or visible[0].get_attribute("type") != "button":
                    raise Intervention(State.BLOCKED, "unsafe-or-excessive-page-transition")
                visible[0].click()
                step += 1
                continue
            if not uploaded:
                raise Intervention(State.HUMAN_INPUT_REQUIRED, "verified-resume-upload-needed")
            self.submit_button(form)
            scope = SubmissionScope(employer=job.employer, job_key=job.key, job_url=job.url, form_url=self.guard.url,
                                    destination=ORIGIN + self.portal.path + "/submit", session_required=bool(self.fixture.challenge))
            self.prepared = Prepared(job_key=job.key, profile_revision=candidate.revision, resume=resume,
                                     fields=tuple(record.review_record() for record in recorded.values()),
                                     answers=tuple(answers.values()), submission_scope=scope)
            self.final_snapshot = tuple(field.review_record() for field in controls)
            return self.prepared
        raise Intervention(State.BLOCKED, "browser-pass-limit")

    def _apply(self, form: Locator, field: Control, action: FillAction, document: bytes) -> None:
        self._check_form(form)
        apply_action(form, field, action, document)

    def submit_button(self, form: Locator) -> Locator:
        self._check_form(form)
        buttons = [button for button in form.get_by_role("button").all() if button.get_attribute("type") == "submit" and button.is_visible()]
        if len(buttons) != 1 or any(buttons[0].get_attribute(name) is not None for name in ("formaction", "formmethod", "formtarget", "formnovalidate")):
            raise Intervention(State.BLOCKED, "unexpected-submission-control")
        return buttons[0]

    def submit(self, form: Locator, attempt: str) -> str | None:
        self._check_form(form)
        if not self.prepared or not self.prepared.submission_scope or self.guard.url != self.prepared.submission_scope.form_url:
            return None
        controls = self._discover(form)
        if tuple(field.review_record() for field in controls) != self.final_snapshot:
            return None
        now = {field.name: field for field in controls}
        for answer in self.prepared.answers:
            values = answer.submitted_values if answer.submitted_values is not None else (answer.submitted_value,) if answer.submitted_value is not None else ()
            if answer.name not in now or now[answer.name].current != values:
                return None
        self.portal.attempt = attempt
        try:
            destination = self.prepared.submission_scope.destination
            with self.page.expect_response(lambda response: response.url == destination and response.request.method == "POST", timeout=3500):
                self.submit_button(form).click()
            self.guard.wait_for_url(destination, wait_until="domcontentloaded", timeout=3500)
            if self.guard.url != self.prepared.submission_scope.destination:
                return None
            if self.guard.get_by_role("alert").count():
                raise Intervention(State.SUBMISSION_AMBIGUOUS, "server-validation-reported", self.guard.get_by_role("alert").first.inner_text()[:160])
            reference = self.guard.locator("output#reference")
            heading = self.guard.get_by_role("heading", name=self.adapter.confirmation, exact=True)
            if reference.count() == heading.count() == 1:
                receipt = reference.inner_text()
                if re.fullmatch(r"HERMES-[A-F0-9]{32}", receipt):
                    return receipt
            return None
        finally:
            self.portal.attempt = None


def apply_action(form: Locator, field: Control, action: FillAction, document: bytes) -> None:
    target = control_locator(form, field)
    if action.field_id != field.id or (action.action != "radio" and target.count() != 1):
        raise Intervention(State.HUMAN_INPUT_REQUIRED, "stale-or-ambiguous-control")
    if action.action == "upload":
        target.set_input_files({"name": "resume.pdf", "mimeType": "application/pdf", "buffer": document})
    elif action.action == "radio":
        option = [node for node in target.all() if node.get_attribute("value") == action.values[0] and node.is_enabled() and node.is_visible()]
        if len(option) != 1:
            raise Intervention(State.HUMAN_INPUT_REQUIRED, "radio-option-changed")
        option[0].check()
    elif action.action == "select":
        target.select_option(list(action.values))
    elif action.action in {"check", "uncheck"}:
        target.set_checked(action.action == "check")
    elif action.action == "combobox":
        list_id = target.get_attribute("aria-controls") or ""
        if not list_id or len(list_id) > 100 or any(not (char.isascii() and (char.isalnum() or char in "-_")) for char in list_id):
            raise Intervention(State.HUMAN_INPUT_REQUIRED, "combobox-unresolved")
        target.click()
        if target.get_attribute("aria-autocomplete") == "list":
            target.fill(action.values[0])
        option = [item for item in form.locator(f'[id="{list_id}"]').get_by_role("option").all()
                  if (item.get_attribute("data-value") or item.inner_text()) == action.values[0] and item.is_visible()]
        if len(option) != 1:
            raise Intervention(State.HUMAN_INPUT_REQUIRED, "combobox-option-changed")
        option[0].click()
    else:
        target.fill(action.values[0])
