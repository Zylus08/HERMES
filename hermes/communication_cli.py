"""Owner-facing Gmail, communications, deadline and follow-up commands."""

from pathlib import Path

from .candidate import read_bounded
from .gmail import DesktopClient, Gmail, configured, connect, disconnect, status
from .liaison import CATEGORIES, Contact, Liaison, Scope
from .mail_intelligence import from_gmail
from .provider import build_provider
from .provider_setup import config_for
from .sentinel import Lifecycle, Sentinel, Target
from .store import Conflict, Store


NAMES = {"gmail", "communications", "deadlines", "followups"}


def parser(sub) -> None:
    gmail = sub.add_parser("gmail", help="Manage the installed-app Gmail connection")
    actions = gmail.add_subparsers(dest="mail_command", required=True)
    attach = actions.add_parser("connect")
    attach.add_argument("client", type=Path)
    attach.add_argument("--email", required=True)
    attach.add_argument("--capability", choices=("read", "draft", "send"), action="append")
    actions.add_parser("status")
    sync = actions.add_parser("sync")
    sync.add_argument("--lookback", type=int, default=30)
    sync.add_argument("--pages", type=int, default=5)
    sync.add_argument("--configured-provider", action="store_true")
    remove = actions.add_parser("disconnect")
    remove.add_argument("--confirm", required=True, choices=("REVOKE-GOOGLE-ACCESS", "REMOVE-LOCAL-CONNECTION"))
    communications = sub.add_parser("communications", help="Review recruiting mail and authorize exact messages")
    actions = communications.add_subparsers(dest="mail_command", required=True)
    inbox = actions.add_parser("inbox")
    inbox.add_argument("--needs-review", action="store_true")
    for name in ("thread", "review", "lifecycle", "cancel", "revoke", "reconcile"):
        action = actions.add_parser(name)
        action.add_argument("id")
        if name in {"review", "cancel"}:
            action.add_argument("--offline", action="store_true")
    association = actions.add_parser("associate")
    association.add_argument("id")
    association.add_argument("--action", choices=("confirm", "reject", "unrelated"), required=True)
    association.add_argument("--application")
    record = actions.add_parser("record")
    record.add_argument("application")
    record.add_argument("state", type=Lifecycle, choices=list(Lifecycle))
    record.add_argument("--evidence", required=True)
    for name in ("register-application", "register-contact"):
        action = actions.add_parser(name)
        action.add_argument("file", type=Path)
        action.add_argument("--confirm", required=True, choices=("SOURCE-REVIEWED",))
    actions.add_parser("contacts")
    actions.add_parser("suppress").add_argument("address")
    draft = actions.add_parser("draft")
    draft.add_argument("application")
    draft.add_argument("--contact", required=True)
    draft.add_argument("--category", choices=sorted(CATEGORIES), required=True)
    draft.add_argument("--subject")
    draft.add_argument("--cc", action="append", default=[])
    draft.add_argument("--bcc", action="append", default=[])
    draft.add_argument("--approved-pdf", type=Path, action="append", default=[])
    draft.add_argument("--include-resume", action="store_true")
    draft.add_argument("--application-email")
    draft.add_argument("--instruction")
    draft.add_argument("--offline-sender")
    draft.add_argument("--draft-only", action="store_true")
    draft.add_argument("--tone", choices=("professional", "research", "formal", "direct"), default="professional")
    draft.add_argument("--length", choices=("short", "standard", "detailed"), default="short")
    approval = actions.add_parser("approve")
    approval.add_argument("--manifest", action="append", required=True, metavar="ID=SHA256")
    approval.add_argument("--maximum", type=int, default=1)
    approval.add_argument("--minutes", type=int, default=20)
    approval.add_argument("--confirm", required=True, choices=("SEND-REVIEWED-MAIL",))
    send = actions.add_parser("send")
    send.add_argument("id")
    send.add_argument("--grant", required=True)
    publish = actions.add_parser("publish-draft")
    publish.add_argument("id")
    publish.add_argument("--manifest", required=True)
    publish.add_argument("--confirm", required=True, choices=("COPY-REVIEWED-DRAFT-TO-GMAIL",))
    deadlines = sub.add_parser("deadlines", help="Review local deadlines and export calendar reminders")
    actions = deadlines.add_subparsers(dest="mail_command", required=True)
    actions.add_parser("list")
    actions.add_parser("reminders")
    actions.add_parser("export").add_argument("path", type=Path)
    followups = sub.add_parser("followups", help="Review eligible local follow-up recommendations")
    actions = followups.add_subparsers(dest="mail_command", required=True)
    actions.add_parser("review").add_argument("--days", type=int, default=10)


def _account(store: Store, offline: bool = False) -> str:
    current = configured(store)
    if offline or not current:
        return "offline"
    return current.account


def dispatch(args, store: Store) -> object:
    command = args.mail_command
    if args.command == "gmail":
        if command == "connect":
            return connect(store, DesktopClient.load(args.client), args.email, args.capability or ["read"])
        if command == "status":
            return status(store)
        if command == "disconnect":
            return disconnect(store, revoke=args.confirm == "REVOKE-GOOGLE-ACCESS")
        provider = build_provider(config_for(store)) if args.configured_provider else None
        return Sentinel(store).sync(Gmail(store), lookback=args.lookback, pages=args.pages, provider=provider)
    service = Liaison(store)
    account = _account(store, getattr(args, "offline", False))
    if args.command == "followups":
        return service.followups(args.days)
    if args.command == "deadlines":
        if command == "export":
            return service.sentinel.export_ics(account, args.path)
        deadlines = service.sentinel.upcoming(account)
        return [row for row in deadlines if row["priority"] == "high"] if command == "reminders" else deadlines
    if command == "inbox":
        rows = service.sentinel.messages(account)
        return [row for row in rows if row["action"] == "review" or row["classification"]["review"]] if args.needs_review else rows
    if command == "review":
        return service.review(args.id, account)
    if command == "thread":
        if not any(row["classification"]["thread"] == args.id for row in service.sentinel.messages(account)):
            raise Conflict("Review a recruitment-linked message before fetching its thread metadata")
        data = Gmail(store).thread(args.id)
        return [from_gmail(message).model_dump(mode="json", exclude={"body"}) for message in data.get("messages", [])]
    if command == "lifecycle":
        return service.sentinel.lifecycle(args.id)
    if command == "associate":
        service.sentinel.review(account, args.id, args.action, args.application)
        return {"message": args.id, "decision": args.action}
    if command == "record":
        service.sentinel.owner_event(args.application, args.state, args.evidence)
        return service.sentinel.lifecycle(args.application)
    if command == "register-application":
        target = Target.model_validate_json(read_bounded(args.file))
        service.sentinel.register_target(target)
        return {"application": target.id}
    if command == "register-contact":
        contact = Contact.model_validate_json(read_bounded(args.file))
        service.register(contact)
        return {"contact": contact.id}
    if command == "contacts":
        return store.private_settings("m7:contact:")
    if command == "suppress":
        service.suppress(args.address)
        return {"suppression_recorded": True}
    if command == "draft":
        return service.prepare(args.application, args.contact, args.category, subject=args.subject, cc=tuple(args.cc), bcc=tuple(args.bcc),
                               documents=tuple(args.approved_pdf), include_resume=args.include_resume, requested_email=args.application_email,
                               instruction=args.instruction or "", mode=Scope.DRAFT_ONLY if args.draft_only else Scope.REVIEW_REQUIRED,
                               tone=args.tone, length=args.length, offline_sender=args.offline_sender)
    if command == "revoke":
        service.revoke(args.id, account)
        return {"revoked": args.id}
    if command == "cancel":
        service.cancel(args.id, account)
        return service.review(args.id, account)
    gmail = Gmail(store)
    if command == "approve":
        reviewed = dict(entry.split("=", 1) for entry in args.manifest if "=" in entry)
        if len(reviewed) != len(args.manifest):
            raise ValueError("Supply each exact message ID and digest once")
        return {"grant": service.approve(gmail, reviewed, maximum=args.maximum, minutes=args.minutes)}
    if command == "send":
        return service.send(gmail, args.id, args.grant)
    if command == "publish-draft":
        return service.publish_draft(gmail, args.id, args.manifest)
    return service.reconcile(gmail, args.id)
