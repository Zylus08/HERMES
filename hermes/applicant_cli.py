import sys
from pathlib import Path
from uuid import UUID

from playwright.sync_api import Error as BrowserError, Page

from .applicant_browser import NativeOperator
from .applicant_ledger import ApplicantLedger
from .applicant_packet import packet
from .applicant_policy import BrowserBlocked, BrowserPermission
from .applicant_workflow import analyze_batch, export_resume, intake
from .candidate import read_bounded
from .ingestion import read_urls
from .models import Role, Weights
from .provider import build_provider
from .provider_setup import config_for
from .resolver import sanitize
from .store import Conflict, Store


def parser(sub) -> None:
    command = sub.add_parser("applicant", help="Browser-native batches and local applicant handoff")
    operations = command.add_subparsers(dest="applicant_command", required=True)
    add = operations.add_parser("intake", help="Resolve pasted links, negotiate capabilities and prepare a local batch")
    add.add_argument("urls", nargs="*")
    add.add_argument("--file", action="append", type=Path, default=[])
    add.add_argument("--role", type=Role, choices=list(Role))
    add.add_argument("--discover", action="store_true", help="Run employer-scoped fallback for each recorded opportunity")
    start = operations.add_parser("work", help="Run one stage for all permissioned applications in a batch")
    start.add_argument("id", nargs="?", type=UUID)
    start.add_argument("--batch", type=UUID)
    start.add_argument("--stage", choices=("inspect", "fill", "submit"), default="inspect")
    start.add_argument("--headless", action="store_true")
    start.add_argument("--interactive-auth", action="store_true")
    start.add_argument("--hold", type=int, choices=range(0, 121), default=0, metavar="0..120")
    start.add_argument("--configured-provider", action="store_true")
    for name in ("review", "report"):
        command = operations.add_parser(name)
        command.add_argument("id", nargs="?", type=UUID)
        command.add_argument("--batch", type=UUID)
    for name in ("match", "prepare"):
        operation = operations.add_parser(name, help="Evaluate verified evidence and prepare private applicant materials")
        operation.add_argument("id", nargs="?", type=UUID)
        operation.add_argument("--batch", type=UUID)
        operation.add_argument("--weights", type=Path)
        if name == "prepare":
            operation.add_argument("--description", type=Path)
            operation.add_argument("--role", type=Role, choices=list(Role))
        else:
            operation.add_argument("--configured-provider", action="store_true")
    grant = operations.add_parser("approve", help="Record separate owner consent for an exact reviewed action plan")
    grant.add_argument("id", nargs="?", type=UUID)
    grant.add_argument("--batch", type=UUID)
    grant.add_argument("--manifest", action="append", default=[], required=True)
    grant.add_argument("--confirm", choices=("FILL-REVIEWED-FORM", "SUBMIT-REVIEWED-FORM"), required=True)
    for name in ("revoke-grant", "pause", "resume", "revoke-session", "reconcile"):
        operations.add_parser(name).add_argument("id", type=UUID)
    handoff = operations.add_parser("handoff", help="Review the saved checklist, optionally open your normal browser")
    handoff.add_argument("id", type=UUID)
    handoff.add_argument("--open", action="store_true")
    alternatives = operations.add_parser("alternatives", help="Find alternatives for a closed or unsuitable opening")
    alternatives.add_argument("id", type=UUID)
    alternatives.add_argument("--related", action="store_true")
    packet_cmd = operations.add_parser("packet", help="Render a private applicant handoff packet")
    packet_cmd.add_argument("id", type=UUID)
    packet_cmd.add_argument("--format", choices=("text", "html", "json"), default="text")
    packet_cmd.add_argument("--output", type=Path)
    packet_cmd.add_argument("--resume", type=Path)
    packet_cmd.add_argument("--open", action="store_true")
    export = operations.add_parser("export-resume")
    export.add_argument("id", type=UUID)
    export.add_argument("path", type=Path)
    recorded = operations.add_parser("manual-confirm", help="Record an owner-reported receipt without marking it independently verified")
    recorded.add_argument("id", type=UUID)
    recorded.add_argument("--reference", required=True)
    recorded.add_argument("--source", required=True)
    capability = operations.add_parser("permission", help="Manage a separate browser workflow permission")
    capabilities = capability.add_subparsers(dest="capability_command", required=True)
    capabilities.add_parser("schema")
    capabilities.add_parser("list")
    enroll = capabilities.add_parser("register")
    enroll.add_argument("path", type=Path)
    enroll.add_argument("--confirm", required=True, choices=("BROWSER-PERMISSION-REVIEWED",))
    capabilities.add_parser("revoke").add_argument("permission_id")


def _owner(page: Page) -> bool:
    print("Complete the reviewed sign-in navigation in the guarded Chromium window. HERMES waits for up to 120 seconds.", file=sys.stderr)
    initial = page.url
    try:
        page.wait_for_url(lambda url: url != initial, wait_until="domcontentloaded", timeout=120_000)
        return True
    except BrowserError:
        return False


def _selection(args) -> tuple[str | None, str | None]:
    app = str(args.id) if args.id else None
    batch = str(args.batch) if args.batch else None
    if (app is None) == (batch is None):
        raise ValueError("Choose exactly one applicant ID or --batch")
    return app, batch


def dispatch(args, store: Store) -> object:
    ledger = ApplicantLedger(store)
    name = args.applicant_command
    if name == "intake":
        sources = [url.strip() for text in args.urls for url in text.splitlines() if url.strip()]
        for path in args.file:
            sources.extend(item for item in read_urls(path) if item.strip())
        queued = intake(ledger, sources, role=args.role)
        if args.discover:
            from .hunter import Hunter

            service = Hunter(store)
            for item in queued["applications"]:
                if item.get("id"):
                    try:
                        item["discovery"] = service.alternatives(item["id"], only_alternatives=False)
                    except (BrowserBlocked, Conflict, ValueError) as error:
                        item["discovery"] = {"outcome": "review-required", "reason": str(error)}
        return queued
    if name == "permission":
        operation = args.capability_command
        if operation == "schema":
            return BrowserPermission.model_json_schema()
        if operation == "list":
            return [{"permission": item.id, "origin": item.origin, "job_key": item.key,
                     "operations": sorted(item.operations), "expires_at": item.expires_at} for item in ledger.permissions()]
        if operation == "register":
            permission = BrowserPermission.model_validate_json(read_bounded(args.path))
            ledger.register(permission)
            return {"registered": permission.id, "job_key": permission.key}
        ledger.revoke(args.permission_id)
        return {"revoked": args.permission_id}
    if name in {"work", "review", "report", "approve", "match", "prepare"}:
        app, batch = _selection(args)
        if name == "work":
            if args.interactive_auth and args.headless:
                raise ValueError("Owner authentication requires a visible browser")
            channel = None if args.channel == "chromium" else args.channel
            return NativeOperator(ledger, channel=channel, visible=not args.headless, hold=args.hold,
                                  provider=config_for(store) if args.configured_provider else None,
                                  owner=_owner if args.interactive_auth else None).work(batch=batch, app=app, stage=args.stage)
        rows = ledger.rows(batch=batch, app=app)
        if not rows:
            raise BrowserBlocked("No applicant workflow items match this selection")
        if name == "review":
            return [ledger.review(row["id"]) for row in rows]
        if name == "report":
            return [ledger.report(row["id"]) for row in rows]
        if name in {"match", "prepare"}:
            weights = Weights.model_validate_json(read_bounded(args.weights)) if args.weights else None
            provider = build_provider(config_for(store)) if getattr(args, "configured_provider", False) else None
            description = read_bounded(args.description).decode("utf-8-sig")[:30_000] if getattr(args, "description", None) else None
            return analyze_batch(ledger, rows, prepare=name == "prepare", weights=weights, description=description,
                                 role=getattr(args, "role", None), provider=provider)
        submit = args.confirm == "SUBMIT-REVIEWED-FORM"
        if app:
            if len(args.manifest) != 1:
                raise ValueError("Provide exactly one manifest digest for an application")
            ledger.approve(app, args.manifest[0], submit=submit)
            return {"approved": [app], "submit": submit}
        allowed = {row["id"] for row in rows}
        approved, blocked = [], []
        for entry in args.manifest:
            identity, marker, digest = entry.partition("=")
            if not marker or identity not in allowed:
                raise ValueError("Use --manifest APPLICATION_ID=MANIFEST_SHA256 for a selected batch item")
            try:
                ledger.approve(identity, digest, submit=submit)
                approved.append(identity)
            except BrowserBlocked as exc:
                blocked.append({"id": identity, "reason": str(exc)})
        return {"approved": approved, "blocked": blocked, "submit": submit}
    app = str(args.id)
    if name == "alternatives":
        from .hunter import Hunter

        return Hunter(store).alternatives(app, include_related=args.related)
    if name in {"handoff", "packet"}:
        review = ledger.review(app)
        result = packet(ledger, app, args.format, args.output) if name == "packet" else review
        if name == "packet" and args.resume:
            export_resume(ledger, app, args.resume)
        if args.open:
            import webbrowser

            open_url = review["checklist"].get("handoff_url")
            if not open_url or sanitize(open_url) != open_url:
                raise BrowserBlocked("No safe manual applicant URL is recorded")
            opened = webbrowser.open(open_url)
            if isinstance(result, dict):
                result["opened_in_normal_browser"] = opened
            elif not opened:
                print("The browser could not be opened. Use the application URL in your packet.", file=sys.stderr)
        return result
    if name == "export-resume":
        return export_resume(ledger, app, args.path)
    if name == "manual-confirm":
        ledger.manual(app, args.source, args.reference)
    elif name == "revoke-grant":
        ledger.revoke_grant(app)
    elif name in {"pause", "resume"}:
        ledger.pause(app, name == "pause")
    elif name == "revoke-session":
        ledger.revoke_session(app)
    elif name == "reconcile":
        with store.worker():
            ledger.recover()
    return ledger.report(app)
