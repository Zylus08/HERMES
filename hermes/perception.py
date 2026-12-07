"""Typed structural observations from a bounded, read-only DOM probe."""

import json
import re
from hashlib import sha256

from playwright.sync_api import Locator
from pydantic import Field

from .models import Model


MAX_CONTROLS = 100
SAFE_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_.\[\]-]{0,95}\Z")
REVIEW_WORDS = re.compile(r"\b(attest\w*|certif(?:y|ies|ied|ying)|certification of (?:truth|accuracy|compliance)|consent|perjury|demographic\w*|gender|race|ethnicity|disabilit\w*|veteran|password|passcode|captcha|mfa|social security|sponsorship|work authorization|salary|compensation)\b", re.I)


class Option(Model):
    label: str
    value: str
    enabled: bool = True


class Control(Model):
    id: str
    name: str
    label: str
    kind: str
    required: bool
    visible: bool
    enabled: bool
    current: tuple[str, ...] = ()
    options: tuple[Option, ...] = ()
    constraints: dict[str, str] = Field(default_factory=dict)
    legend: str = ""
    context: str = ""
    autocomplete: str = ""
    error: str = ""
    locator_strategy: str
    confidence: float = 0
    sensitivity: str = "personal"

    def review_record(self) -> str:
        # Raw values and constraint-validation messages can contain private data.
        return self.model_dump_json(exclude={"current", "error"})


PROBE = """nodes => nodes.slice(0, 101).map(e => {
    const root = e.getRootNode();
    const resolve = ids => (ids || '').split(/\\s+/).map(id => id && root.getElementById(id)?.textContent?.trim()).filter(Boolean).join(' ');
    const text = (value, count=160) => (value || '').replace(/\\s+/g, ' ').trim().slice(0, count);
    const group = e.closest('fieldset');
    const legend = text(group?.querySelector(':scope > legend')?.textContent);
    const label = text(resolve(e.getAttribute('aria-labelledby')) || e.getAttribute('aria-label') ||
        Array.from(e.labels || []).map(l => l.textContent).join(' ') || e.getAttribute('placeholder') || e.title);
    const native = e.tagName.toLowerCase();
    const combo = e.getAttribute('role') === 'combobox' && native !== 'select';
    const kind = combo ? 'combobox' : native === 'input' ? e.type : native;
    const target = combo ? root.getElementById(e.getAttribute('aria-controls')) : null;
    const options = native === 'select' ? Array.from(e.options).map(o => ({label:text(o.label), value:text(o.value), enabled:!o.disabled && !o.closest('optgroup[disabled]')})) :
        combo ? Array.from(target?.querySelectorAll('[role=option]') || []).map(o => ({label:text(o.textContent), value:text(o.dataset.value || o.textContent), enabled:o.getAttribute('aria-disabled') !== 'true'})) : [];
    const checked = e.checked ? [text(e.value)] : [];
    const values = kind === 'file' ? Array.from(e.files || [], f => f.name) : kind === 'radio' || kind === 'checkbox' ? checked :
        native === 'select' ? Array.from(e.selectedOptions, o => text(o.value)) : e.value ? [text(e.value, 4000)] : [];
    const constraints = {};
    for (const key of ['pattern','min','max','minlength','maxlength','accept','multiple','readonly','step']) {
        if (e.hasAttribute(key)) constraints[key] = text(e.getAttribute(key), 160);
    }
    return {name:text(e.name || e.getAttribute('data-name'),96), label, kind, legend, constraints, options:options.slice(0,40),
        required:e.required === true || e.getAttribute('aria-required') === 'true',
        visible:e.getClientRects().length > 0 && getComputedStyle(e).visibility === 'visible',
        enabled:!e.matches(':disabled,[aria-disabled=true]') && !e.readOnly,
        context:text(resolve(e.getAttribute('aria-describedby')) || e.parentElement?.querySelector('[role=note]')?.textContent,240),
        current:values, wire:text(e.value,160), autocomplete:text(e.getAttribute('autocomplete'),80),
        error:e.validity?.valid === false ? text(e.validationMessage,120) : text(resolve(e.getAttribute('aria-errormessage')),120)};
})"""


def control_locator(form: Locator, field: Control) -> Locator:
    if not SAFE_NAME.fullmatch(field.name):
        raise ValueError("Field has no safe stable locator")
    return form.locator(f'[name="{field.name}"]')


def discover(form: Locator, scope: str, *, hidden_options: bool = False) -> tuple[Control, ...]:
    rows = form.locator('input, textarea, select, [role="combobox"], [contenteditable=true]').evaluate_all(PROBE)
    if len(rows) > MAX_CONTROLS:
        raise ValueError("Form exceeds controlled field limit")
    fields: dict[str, Control] = {}
    for index, row in enumerate(rows):
        if row["kind"] in {"hidden", "submit", "button", "reset", "image"}:
            continue
        if row["kind"] == "radio":
            label = row["label"]
            row["options"] = [{"label": label, "value": row["wire"], "enabled": row["enabled"] and (row["visible"] or hidden_options)}]
            row["label"] = row["legend"] or label
        row.pop("wire")
        name = row["name"]
        kind = row["kind"]
        stable = (name or f"missing-{index}") + ":" + kind
        row["id"] = sha256(f"{scope}:{stable}".encode()).hexdigest()[:24]
        row["locator_strategy"] = "form-control-name" if SAFE_NAME.fullmatch(name) else "review"
        row["confidence"] = 1 if row["label"] else 0.5 if row["autocomplete"] else 0
        credential = re.fullmatch(r"certifications?(?: \d{1,2})?", row["legend"], re.I) and row["label"].casefold() in {
            "credential name", "credential issuer", "credential issue date", "issuing organization"}
        group = "" if credential else row["legend"]
        row["sensitivity"] = "review" if kind == "password" or REVIEW_WORDS.search(f'{row["label"]} {group} {row["context"]}') else "personal"
        field = Control.model_validate(row)
        previous = fields.get(stable)
        if previous and kind == "radio":
            field = previous.model_copy(update={"options": (*previous.options, *field.options), "required": previous.required or field.required,
                                                "visible": previous.visible or field.visible, "enabled": previous.enabled or field.enabled,
                                                "current": (*previous.current, *field.current), "error": previous.error or field.error})
        elif previous:
            raise ValueError("Duplicate non-radio control name")
        fields[stable] = field
    return tuple(fields.values())


def visible_errors(form: Locator) -> tuple[str, ...]:
    nodes = form.locator('[role="alert"], [aria-live="assertive"], [data-validation-error]').all()
    return tuple(text for node in nodes[:20] if node.is_visible() and (text := node.inner_text()[:160].strip()))


def state_key(fields: tuple[Control, ...], step: int) -> str:
    state = [(field.id, field.visible, field.enabled, field.current, bool(field.error)) for field in fields]
    return sha256(json.dumps([step, state]).encode()).hexdigest()
