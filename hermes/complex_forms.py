"""Canonical sections and lossless, explicit form value normalization."""

import re
from collections import defaultdict
from datetime import date
from decimal import Decimal
from urllib.parse import urlsplit

from .models import Fact, Model
from .perception import Control


GROUP = re.compile(r"^(education|employment|address|skills|certifications?|screening|disclosures?|personal information)(?:\s+(\d{1,2}))?$", re.I)
COUNTRIES = (("us", "usa", "united states", "united states of america"), ("uk", "gb", "united kingdom"),
             ("ca", "canada"), ("in", "india"), ("de", "germany"), ("au", "australia"))
REGIONS = (("ca", "california"), ("ny", "new york"), ("wa", "washington"), ("on", "ontario"),
           ("bc", "british columbia"), ("mh", "maharashtra"), ("ka", "karnataka"), ("dl", "delhi"))
DEGREES = (("bsc", "bs", "b.s.", "b.sc.", "bachelor of science"), ("msc", "ms", "m.s.", "m.sc.", "master of science"),
           ("btech", "b.tech", "bachelor of technology"), ("mtech", "m.tech", "master of technology"),
           ("phd", "ph.d.", "doctor of philosophy"))


class FormSection(Model):
    id: str
    title: str
    category: str
    index: int | None
    required: tuple[str, ...]
    optional: tuple[str, ...]
    validation: dict[str, dict[str, str]]
    visible: bool
    completion: str
    sensitivity: str
    authorization: str = "exact-manifest"


def sections(fields: tuple[Control, ...], prepared: set[str]) -> tuple[FormSection, ...]:
    groups: dict[str, list[Control]] = defaultdict(list)
    for field in fields:
        groups[field.legend or "Application"].append(field)
    results = []
    for title, controls in groups.items():
        group = GROUP.fullmatch(title)
        category = group[1].casefold() if group else "general"
        index = int(group[2]) if group and group[2] else None
        sensitive = any(field.sensitivity == "review" for field in controls)
        results.append(FormSection(id=controls[0].id, title=title, category=category, index=index,
                                   required=tuple(field.id for field in controls if field.required),
                                   optional=tuple(field.id for field in controls if not field.required),
                                   validation={field.id: field.constraints for field in controls if field.constraints},
                                   visible=any(field.visible for field in controls),
                                   completion="owner-review" if sensitive or any(field.required and field.id not in prepared for field in controls) else "prepared",
                                   sensitivity="review" if sensitive else "personal"))
    return tuple(results)


def _enum(value: str, field: Control, aliases: tuple[tuple[str, ...], ...]) -> str:
    choices = [option.label for option in field.options if option.enabled and option.value]
    if any(choice.casefold() == value.casefold() for choice in choices):
        return value
    accepted = next((group for group in aliases if value.casefold() in group), ())
    matches = [choice for choice in choices if choice.casefold() in accepted]
    return matches[0] if len(matches) == 1 else value


def normalize(key: str, field: Control, fact: Fact, facts: dict[str, Fact]) -> tuple[str, ...] | None:
    value = fact.value
    if isinstance(value, tuple):
        return value
    text = "Yes" if value is True else "No" if value is False else str(value)
    if field.kind in {"date", "month"}:
        if field.kind == "month" and re.fullmatch(r"\d{4}-(?:0[1-9]|1[0-2])", text):
            return (text,)
        try:
            day = date.fromisoformat(text)
        except ValueError:
            return None
        return (day.isoformat(),) if field.kind == "date" else None
    if key.endswith(".gpa") and field.kind == "number":
        match = re.fullmatch(r"(\d{1,3}(?:\.\d{1,4})?)(?:\s*/\s*(\d{1,3}(?:\.\d{1,4})?))?", text)
        expected = re.search(r"(\d+(?:\.\d+)?)\s*(?:-point|point|scale)", field.context.casefold())
        explicit = facts.get(f"{key}_scale")
        source_scale = match[2] if match and match[2] else str(explicit.value) if explicit else ""
        if not match or expected and (not re.fullmatch(r"\d{1,3}(?:\.\d{1,4})?", source_scale) or Decimal(expected[1]) != Decimal(source_scale)):
            return None
        if source_scale and (not re.fullmatch(r"\d{1,3}(?:\.\d{1,4})?", source_scale) or Decimal(match[1]) > Decimal(source_scale)):
            return None
        if not expected and match[2]:
            return None
        return (match[1],)
    if key.endswith(".url"):
        try:
            parts = urlsplit(text)
            if parts.scheme not in {"https", "http"} or not parts.hostname or parts.username or parts.password or any(c.isspace() for c in text):
                return None
        except ValueError:
            return None
    international = re.search(r"\b(?:e\.164|international format without spaces)\b", field.context, re.I)
    if field.kind == "tel" and international and text.startswith("+") and re.fullmatch(r"\+[\d ()-]{5,35}", text):
        normalized = "+" + re.sub(r"[^0-9]", "", text)
        if 8 <= len(normalized) <= 16:
            text = normalized
    aliases = COUNTRIES if key.endswith(".country") else REGIONS if key.endswith(".region") else DEGREES if key.endswith(".degree") else ()
    return (_enum(text, field, aliases),)
