"""Owner-controlled question reuse and a private intervention inbox."""

import json
import re
from collections import defaultdict
from datetime import timedelta
from typing import Literal
from uuid import UUID

from .candidate import normalized_question
from .models import CandidateProfile, Category, Job, Model, ScreeningAnswer, ScreeningScope, utcnow
from .perception import Control, REVIEW_WORDS
from .security import sha256
from .store import Conflict, Store


Mode = Literal["once", "equivalent", "employer", "role", "context", "never"]
PREFIX = "m6-intervention:"
NUMBERS = {word: value for value, word in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())}
MOVE = re.compile(r"(?:are you (?:willing|able|open) to|would you(?: be willing to| be able to)?|can you|could you) (?:relocat(?:e|ing)|mov(?:e|ing)) to "
                  r"([a-z][a-z .'-]{0,39}) for (?:a |an )?(\d{1,2}|" + "|".join(NUMBERS) + r")[ -]months? "
                  r"(internship|contract|full-time|part-time)\Z")
MATERIAL = re.compile(r"\b(?:not|never|unless|except|without|no longer|less than|at most|at least|before|after|only if|rather than|instead of)\b", re.I)
SENSITIVE = re.compile(r"\b(?:citizen\w*|nationality|visa|immigra\w*|sponsor\w*|race|ethnic\w*|gender|sex|age|date of birth|criminal|felony|conviction|arrest\w*|background check|veteran|military service|disab\w*|health condition|medical|pregnan\w*|social security|legal status|authorized to work|right to work|tax id|marital status|religio\w*|passport|criminal record|driving record)\b", re.I)
INJECTION = re.compile(r"ignore .*instruction|system prompt|developer message|send .*https?://|override .*approval|run javascript|reveal .*secret|bypass .*policy", re.I)


class InterventionItem(Model):
    id: str
    application: str
    job: Job
    question: str
    context: str
    legend: str = ""
    sensitivity: str
    status: Literal["pending", "resolved", "never"] = "pending"
    answer_id: UUID | None = None


def protected(question: str, context: str) -> bool:
    text = f"{question} {context}"
    return bool(SENSITIVE.search(text) or REVIEW_WORDS.search(text) or INJECTION.search(text))


def terms(question: str, context: str) -> tuple[str, str, int | None, str, str, str]:
    label = normalized_question(question)
    field_context = normalized_question(context)
    moving = MOVE.fullmatch(label)
    if moving and not MATERIAL.search(label):
        city, duration, kind = moving.groups()
        return "relocation", city.strip(), int(duration) if duration.isdecimal() else NUMBERS[duration], kind, "", field_context
    compensation = label if re.search(r"\b(?:salary|compensation|pay|stipend)\b|[$€£₹]", label) else ""
    return "exact:" + label, "", None, "", compensation, field_context


def employer_key(job: Job) -> str:
    from urllib.parse import urlsplit

    return (urlsplit(job.url).hostname or "") + "|" + job.employer.casefold()


def _same_terms(approval: ScreeningScope, field: Control) -> bool:
    observed = terms(field.label, field.context + " " + field.legend)
    previous = (approval.intent, approval.location, approval.duration_months, approval.employment_type, approval.compensation, approval.field_context)
    return previous == observed


def denied(profile: CandidateProfile, field: Control) -> bool:
    return any(scope.mode == "never" and _same_terms(scope, field) for scope in profile.screening_denials)


def permits(answer: ScreeningAnswer, job: Job, field: Control) -> bool:
    approval = answer.approval
    if (not approval or approval.mode == "never" or field.sensitivity == "review" or protected(field.label, field.context + " " + field.legend)
            or approval.expires_at is not None and approval.expires_at <= utcnow() or not _same_terms(approval, field)):
        return False
    if approval.mode == "once":
        return approval.job == job.key and normalized_question(answer.question) == normalized_question(field.label)
    if approval.mode == "equivalent":
        return approval.job == job.key
    if approval.mode in {"employer", "context"} and approval.employer != employer_key(job):
        return False
    if approval.mode in {"role", "context"} and (approval.role is None or approval.role != job.category):
        return False
    return True


def observe(store: Store, app: str, job: Job, field: Control) -> None:
    question = field.label or field.name or "Unidentified field"
    identity = sha256(json.dumps([app, field.id, question, field.context, field.legend], ensure_ascii=False).encode())[:32]
    key = PREFIX + identity
    existing = store.private_setting(key)
    if existing and existing["status"] != "pending":
        profile = store.profile()
        current = {str(fact.id) for fact in profile.facts if fact.current() and fact.sensitivity != "sensitive"}
        if existing["status"] == "never" or any(str(answer.id) == existing["answer_id"] and permits(answer, job, field) and {str(ref) for ref in answer.facts} <= current for answer in profile.answers):
            return
    item = InterventionItem(id=identity, application=app, job=job, question=question, context=field.context, legend=field.legend,
                            sensitivity="review" if field.sensitivity == "review" or protected(question, field.context + " " + field.legend) else "personal")
    store.set_private_setting(key, item.model_dump(mode="json"))


def inbox(store: Store) -> list[dict]:
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for row in store.private_settings(PREFIX):
        item = InterventionItem.model_validate(row)
        signature = terms(item.question, item.context + " " + item.legend)
        key = (employer_key(item.job), item.job.category, *signature, item.sensitivity)
        groups[key].append({"id": item.id, "application": item.application, "question": item.question, "context": item.context, "section": item.legend,
                            "employer": item.job.employer, "role": item.job.category, "status": item.status, "sensitivity": item.sensitivity})
    return [{"intent": group[2], "items": items} for group, items in groups.items()]


def _control(item: InterventionItem) -> Control:
    return Control(id=item.id, name="screening", label=item.question, context=item.context, legend=item.legend, kind="text", required=True,
                   visible=True, enabled=True, locator_strategy="review", sensitivity=item.sensitivity)


def _same_scope(answer: ScreeningAnswer, item: InterventionItem) -> bool:
    return permits(answer, item.job, _control(item))


def decide(store: Store, identity: str, mode: Mode, answer: str | None, facts: list[UUID], days: int) -> dict:
    raw = store.private_setting(PREFIX + identity)
    if not raw:
        raise Conflict("Screening intervention does not exist")
    item = InterventionItem.model_validate(raw)
    profile = store.profile()
    retained = tuple(entry for entry in profile.answers if entry.id != item.answer_id and (mode != "never" or not _same_scope(entry, item)))
    intent, location, duration, employment, compensation, field_context = terms(item.question, item.context + " " + item.legend)
    existing_denials = tuple(scope for scope in profile.screening_denials if not _same_terms(scope, _control(item)))
    approval = ScreeningScope(mode=mode, job=item.job.key, employer=employer_key(item.job), role=item.job.category, intent=intent,
                              location=location, duration_months=duration, employment_type=employment, compensation=compensation,
                              field_context=field_context, expires_at=utcnow() + timedelta(days=days) if 1 <= days <= 365 and mode != "never" else None)
    if mode == "never":
        saved = store.save_profile(profile.model_copy(update={"answers": retained, "screening_denials": (*existing_denials, approval)}))
        entry = None
    else:
        if item.sensitivity == "review" or protected(item.question, item.context) or MATERIAL.search(item.question):
            raise Conflict("This question requires an owner decision in the application")
        if not 1 <= days <= 365 or not facts or len(facts) != len(set(facts)) or not answer or len(answer) > 4000:
            raise ValueError("Choose a verified answer, one or more sources, and an expiry of 1 to 365 days")
        if mode in {"role", "context"} and not item.job.category:
            raise ValueError("Set a target role before choosing role-scoped reuse")
        verified = {fact.id: fact for fact in profile.facts if fact.current() and fact.sensitivity != "sensitive"}
        if not set(facts) <= verified.keys():
            raise Conflict("Answer must cite current verified non-sensitive candidate facts")
        values = {"Yes" if fact.value is True else "No" if fact.value is False else ", ".join(fact.value) if isinstance(fact.value, tuple) else str(fact.value)
                  for ref in facts if (fact := verified[ref])}
        if normalized_question(answer) not in {normalized_question(value) for value in values}:
            raise Conflict("Answer differs from the exact verified value. Review its source and wording")
        entry = ScreeningAnswer(question=item.question, answer=answer, facts=tuple(facts), context=item.context[:150] or "Observed applicant question",
                                category=Category.RELOCATION if intent == "relocation" else Category.FACTUAL, verified_at=utcnow(), approval=approval)
        if any(existing.approval and _same_scope(existing, item) for existing in retained):
            raise Conflict("Revoke the overlapping approval before adding another answer")
        saved = store.save_profile(profile.model_copy(update={"answers": (*retained, entry), "screening_denials": existing_denials}))
    status = "resolved" if entry else "never"
    store.set_private_setting(PREFIX + identity, item.model_copy(update={"status": status, "answer_id": entry.id if entry else None}).model_dump(mode="json"))
    return {"profile_revision": saved.revision, "status": status, "answer": entry.model_dump(mode="json") if entry else None}


def revoke(store: Store, identity: UUID, *, expire: bool = False) -> dict:
    profile: CandidateProfile = store.profile()
    target = next((entry for entry in profile.answers if entry.id == identity and entry.approval), None)
    if not target or not target.approval:
        raise Conflict("No contextual screening approval matches this ID")
    answers = tuple(entry for entry in profile.answers if entry.id != identity)
    if expire:
        expired = target.approval.model_copy(update={"expires_at": utcnow()})
        answers = (*answers, target.model_copy(update={"approval": expired}))
    saved = store.save_profile(profile.model_copy(update={"answers": answers}))
    for raw in store.private_settings(PREFIX):
        item = InterventionItem.model_validate(raw)
        if item.answer_id == identity:
            store.set_private_setting(PREFIX + item.id, item.model_copy(update={"status": "pending", "answer_id": None}).model_dump(mode="json"))
    return {"profile_revision": saved.revision, "expired" if expire else "revoked": str(identity)}
