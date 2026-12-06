"""Owner review and configuration without manipulating files in the database."""

from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from .candidate import read_bounded, select_resume
from .models import CandidateProfile, Category, Fact, FactValue, Mode, REVIEW_ONLY, Role, ScreeningAnswer, utcnow
from .store import Conflict, Store


Sensitivity = Literal["personal", "sensitive", "public"]
ROLES = tuple(Role(value) for value in Role._value2member_map_)
FACT_PROMPTS: tuple[tuple[str, str, Sensitivity], ...] = (
    ("name", "Full name", "personal"), ("email", "Email address", "personal"),
    ("name.first", "Given name", "personal"), ("name.last", "Family name", "personal"),
    ("phone", "Telephone number", "personal"), ("location.preference", "Location preference", "personal"),
    ("availability.start", "Earliest internship start date or availability (YYYY-MM-DD)", "personal"),
    ("employment.preference", "Employment preference", "personal"),
    ("work.authorization", "Work authorization and applicable jurisdiction", "sensitive"),
)


def role_choices(raw: str) -> tuple[Role, ...]:
    choices: list[Role] = []
    for value in raw.split(","):
        value = value.strip()
        if not value:
            continue
        if value.isascii() and value.isdigit() and 1 <= int(value) <= len(ROLES):
            choices.append(ROLES[int(value) - 1])
        else:
            choices.append(Role(value))
    return tuple(dict.fromkeys(choices))


def readiness_report(store: Store) -> dict[str, Any]:
    profile = store.profile()
    verified = profile.general_facts()
    saved = store.private_setting("owner-preferences") or {}
    target = saved.get("roles", [])
    grouped: dict[str, list[str]] = defaultdict(list)
    for fact in profile.facts:
        if fact.context == "general":
            grouped[fact.key].append(str(fact.value))
    conflicts = sorted(key for key, values in grouped.items() if len(set(values)) > 1)
    missing = sorted({"name", "email"} - verified.keys())
    return {"profile_revision": profile.revision,
            "verified_facts": [{"key": fact.key, "id": str(fact.id), "sensitivity": fact.sensitivity} for fact in profile.facts if fact.current()],
            "unverified_facts": [{"key": fact.key, "id": str(fact.id), "expired_or_unverified": True} for fact in profile.facts if not fact.current()],
            "missing_mandatory_basics": missing, "conflicts": conflicts,
            "registered_documents": [item.model_dump(mode="json") for item in profile.resumes],
            "reviewed_screening_answers": len(profile.answers),
            "application_policy_preference": saved.get("mode", Mode.SUPERVISED),
            "by_role": [{"role": role, "target": role in target, "resume": str(resume.id) if (resume := select_resume(profile, role)) else None,
                         "profile_ready": bool(not missing and not conflicts and resume)} for role in Role]}


def setup(store: Store, ask: Callable[[str], str] = input, inform: Callable[[str], None] = print) -> dict:
    profile = store.profile()
    facts = list(profile.facts)
    resumes = list(profile.resumes)
    answers = list(profile.answers)
    previous = store.private_setting("owner-preferences") or {}
    inform("Candidate review stays local. Keep or revise each proposed claim before HERMES can use it.")
    inform("  ".join(f"{i}. {role.value}" for i, role in enumerate(ROLES, 1)))
    raw_roles = ask("Target role numbers or slugs (comma separated, Enter keeps current): ").strip()
    roles = role_choices(raw_roles) if raw_roles else tuple(Role(value) for value in previous.get("roles", []))

    def record(key: str, value: FactValue, source: str, sensitivity: Sensitivity = "personal", verified: bool = True) -> None:
        current = next((fact for fact in facts if fact.key == key and fact.context == "general" and fact.current()), None)
        if current and current.value == value:
            return
        if current and verified:
            confirm = ask(f"{key} conflicts with a verified fact. Replace [r], keep [k], or retain as unverified [u]? ").strip().lower()
            if confirm == "k":
                return
            if confirm == "r":
                index = facts.index(current)
                facts[index] = current.model_copy(update={"verified": False, "verified_at": None, "context": "superseded"})
            else:
                verified = False
        if not any(fact.key == key and fact.value == value and fact.context == "general" and fact.verified == verified for fact in facts):
            facts.append(Fact(key=key, value=value, source=source, sensitivity=sensitivity, verified=verified,
                              verified_at=utcnow() if verified else None))

    while path_text := ask("Résumé PDF path (Enter finishes importing): ").strip().strip('"'):
        path = Path(path_text).expanduser()
        if path.suffix.casefold() != ".pdf":
            raise ValueError("Register a PDF résumé. Other document types can be staged separately")
        stage = store.stage(path)
        proposal = store.staged(stage)
        for tagged, value in proposal["proposed_claims"].items():
            key = tagged.split(":", 1)[0]
            if key == "skills":
                proposed: FactValue = tuple(item.strip() for item in value.split(",") if item.strip())
            else:
                proposed = value
            decision = ask(f"Proposed {key} = {value!r}. Verify [v], retain unverified [u], or skip [Enter]? ").strip().lower()
            if decision in {"v", "u"}:
                record(key, proposed, f"reviewed-stage:{stage}", verified=decision == "v")
        selected = ask("Résumé role numbers or slugs (Enter uses target roles): ").strip()
        variant = role_choices(selected) if selected else roles
        if not variant:
            raise ValueError("Select at least one role for the résumé variant")
        if any(set(previous.roles) & set(variant) for previous in resumes):
            if ask("Some roles already have a résumé. Replace it for those roles [y/N]? ").strip().lower() != "y":
                continue
            resumes = [entry.model_copy(update={"roles": tuple(role for role in entry.roles if role not in variant)})
                       for entry in resumes if set(entry.roles) - set(variant)]
        label = ask("Résumé label (Enter uses filename): ").strip() or path.stem
        document = read_bounded(path)
        from .security import sha256

        if sha256(document) != proposal["sha256"]:
            raise Conflict("Résumé changed after fact review. Stage and review it again")
        resumes.append(store.register_resume(label, variant, document))

    for key, prompt, sensitivity in FACT_PROMPTS:
        value = ask(f"{prompt} (Enter leaves current value): ").strip()
        if value:
            record(key, value, "owner-wizard-confirmed", sensitivity)
    while question := ask("Screening question to review (Enter finishes): ").strip():
        value = ask("Verified answer: ").strip()
        keys = {item.strip() for item in ask("Supporting verified fact keys (comma separated): ").split(",") if item.strip()}
        evidence = tuple(fact.id for fact in facts if fact.key in keys and fact.current() and fact.context == "general" and fact.sensitivity != "sensitive")
        if not keys or len(evidence) != len(keys) or not value:
            raise ValueError("Screening answers need verified supporting fact keys and a value")
        category = Category(ask("Screening category slug (Enter uses factual): ").strip() or "factual")
        if category in REVIEW_ONLY:
            raise ValueError("Sensitive declarations require manual review")
        context = ask("Applicable context, including material conditions: ").strip()
        scope = ask("Exact job key for this answer (Enter for scoped question text only): ").strip() or None
        semantic = category == Category.RELOCATION and ask("Reuse only when city, duration and employment type are identical [y/N]? ").strip().lower() == "y"
        if semantic:
            from .classification import relocation_context

            if not relocation_context(question):
                raise ValueError("Use an exact answer or specify a parseable location, duration and employment type")
        approved = ScreeningAnswer(question=question, answer=value, facts=evidence, category=category, context=context,
                                   scope=scope, verified_at=utcnow(), reuse="reviewed-equivalents" if semantic else "exact")
        answers = [entry for entry in answers if (entry.question, entry.scope) != (question, scope)] + [approved]
    mode = ask("Preferred application policy: COPILOT or SUPERVISED (Enter keeps current): ").strip().upper() or previous.get("mode", Mode.SUPERVISED)
    if mode not in {Mode.COPILOT, Mode.SUPERVISED}:
        raise ValueError("A standing live grant must be narrowly created for a reviewed batch")
    if ask("Save this owner profile and policy preferences [y/N]? ").strip().lower() != "y":
        return {"saved": False, "note": "Staging or registered-source records from this session remain private"}
    updated = CandidateProfile(revision=profile.revision, facts=tuple(facts), resumes=tuple(resumes), answers=tuple(answers))
    store.save_profile(updated)
    store.set_private_setting("owner-preferences", {"roles": [role.value for role in roles], "mode": mode})
    return {"saved": True, **readiness_report(store)}
