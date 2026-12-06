"""Commands for private candidate evidence, document drafts and screening approvals."""

from pathlib import Path
from uuid import UUID

from . import knowledge, screening
from .applicant_ledger import ApplicantLedger
from .applicant_packet import private_export
from .career_documents import KINDS, generate, recommend, save
from .job_intelligence import evaluate, extract
from .models import EvidenceLink, Job
from .store import Store


NAMES = {"candidate", "resumes", "draft", "screening"}


def parser(sub) -> None:
    candidate = sub.add_parser("candidate", help="Stage and review candidate evidence")
    actions = candidate.add_subparsers(dest="career_command", required=True)
    actions.add_parser("import").add_argument("path", type=Path)
    for action in ("review", "conflicts"):
        actions.add_parser(action).add_argument("stage", type=UUID)
    approve = actions.add_parser("approve", help="Verify explicitly selected claims against one profile revision")
    approve.add_argument("stage", type=UUID)
    approve.add_argument("--claim", type=int, action="append", required=True)
    approve.add_argument("--replace", type=int, action="append", default=[])
    approve.add_argument("--revision", type=int, required=True)
    actions.add_parser("readiness")
    link = actions.add_parser("link", help="Record a relationship between two verified facts")
    link.add_argument("source", type=UUID)
    link.add_argument("relation", choices=("uses-skill", "produced", "supported-by", "demonstrates", "part-of"))
    link.add_argument("target", type=UUID)
    resumes = sub.add_parser("resumes", help="Recommend and tailor reviewed résumés for an applicant workflow")
    resume_actions = resumes.add_subparsers(dest="career_command", required=True)
    resume_actions.add_parser("recommend").add_argument("id", type=UUID)
    tailor = resume_actions.add_parser("tailor")
    tailor.add_argument("id", type=UUID)
    _draft_options(tailor)
    draft = sub.add_parser("draft", help="Generate an evidence-backed document for private review")
    draft.add_argument("kind", choices=tuple(kind for kind in KINDS if kind != "resume"))
    draft.add_argument("id", type=UUID)
    _draft_options(draft)
    screen = sub.add_parser("screening", help="Review and manage contextual screening approvals")
    screen_actions = screen.add_subparsers(dest="career_command", required=True)
    screen_actions.add_parser("review")
    for action in ("resolve", "edit"):
        decision = screen_actions.add_parser(action)
        decision.add_argument("intervention")
        decision.add_argument("--reuse", required=True, choices=("once", "equivalent", "employer", "role", "context", "never"))
        decision.add_argument("--answer")
        decision.add_argument("--fact", type=UUID, action="append", default=[])
        decision.add_argument("--days", type=int, default=30)
    for action in ("expire", "revoke"):
        screen_actions.add_parser(action).add_argument("id", type=UUID)


def _draft_options(args) -> None:
    args.add_argument("--tone", choices=("formal", "direct"), default="formal")
    args.add_argument("--length", choices=("short", "standard", "detailed"), default="standard")
    args.add_argument("--depth", choices=("general", "technical"), default="general")
    args.add_argument("--language", choices=("en", "fr"), default="en")
    args.add_argument("--output", type=Path)


def dispatch(args, store: Store) -> object:
    action = getattr(args, "career_command", None)
    if args.command == "candidate":
        if action == "import":
            stage = store.stage(args.path)
            return knowledge.review(store, stage)
        if action == "readiness":
            return knowledge.readiness(store)
        if action == "link":
            return knowledge.link(store, EvidenceLink(source=args.source, relation=args.relation, target=args.target))
        if action == "approve":
            return knowledge.approve(store, str(args.stage), args.claim, set(args.replace), args.revision)
        report = knowledge.review(store, str(args.stage))
        if action == "conflicts":
            report["claims"] = [row for row in report["claims"] if row["disposition"] != "proposed" or row["claim"]["findings"] or row["other_duplicates"]]
        return report
    if args.command == "screening":
        if action == "review":
            return {"interventions": screening.inbox(store), "approvals": [item.model_dump(mode="json") for item in store.profile().answers if item.approval]}
        if action in {"resolve", "edit"}:
            return screening.decide(store, args.intervention, args.reuse, args.answer, args.fact, args.days)
        return screening.revoke(store, args.id, expire=action == "expire")
    ledger = ApplicantLedger(store)
    checklist = ledger.review(str(args.id))["checklist"]
    if not checklist.get("posting"):
        raise ValueError("Posting preparation is unavailable")
    job = Job.model_validate(checklist["posting"])
    profile = store.profile()
    analysis = extract(job)
    fit = evaluate(job, analysis, profile)
    if action == "recommend":
        return recommend(job, profile, fit)
    if not profile.revision:
        raise ValueError("Review candidate evidence before generating a draft")
    kind = "resume" if action == "tailor" else args.kind
    draft = generate(job, analysis, profile, fit, kind, tone=args.tone, length=args.length, depth=args.depth, language=args.language)
    if args.output:
        path = private_export(args.output, ledger)
        if path.suffix.casefold() not in {".md", ".txt"}:
            raise ValueError("Drafts can be exported as Markdown or text for owner review")
        with path.open("x", encoding="utf-8", newline="\n") as file:
            file.write(draft.text + "\n")
    return save(store, draft)
