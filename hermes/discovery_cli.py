"""CLI for reviewed public opportunity discovery and local watchlists."""

from pathlib import Path
from time import monotonic, sleep

from .candidate import read_bounded
from .hunter import Hunter, Preferences
from .liaison import Liaison
from .models import Role
from .opportunity_sources import Employer
from .store import Conflict, Store


def parser(sub) -> None:
    discovery = sub.add_parser("discover", help="Find and rank genuine public opportunities at a reviewed employer")
    commands = discovery.add_subparsers(dest="discovery_command", required=True)
    register = commands.add_parser("register")
    register.add_argument("path", type=Path)
    register.add_argument("--confirm", choices=("EMPLOYER-SOURCES-REVIEWED",), required=True)
    commands.add_parser("employers")
    for name in ("company", "review", "alternatives", "workflow"):
        action = commands.add_parser(name)
        action.add_argument("id")
        action.add_argument("--related", action="store_true")
    prepare = commands.add_parser("prepare")
    prepare.add_argument("opportunity")
    application = commands.add_parser("email-draft")
    application.add_argument("application")
    application.add_argument("--contact", required=True)
    application.add_argument("--approved-pdf", type=Path, action="append", default=[])
    preferences = commands.add_parser("preferences")
    preferences.add_argument("--file", type=Path)
    watch = commands.add_parser("watchlist")
    watch.add_argument("--add")
    watch.add_argument("--remove")
    watch.add_argument("--every-minutes", type=int, default=360)
    watch.add_argument("--role", action="append", type=Role, choices=list(Role), default=[])
    refresh = commands.add_parser("refresh")
    refresh.add_argument("employer", nargs="?")
    refresh.add_argument("--watch", action="store_true")
    refresh.add_argument("--run-minutes", type=int, default=0)


def dispatch(args, store: Store) -> object:
    service = Hunter(store)
    name = args.discovery_command
    if name == "register":
        employer = Employer.model_validate_json(read_bounded(args.path))
        service.register(employer)
        return {"registered": employer.id, "sources": [source.key for source in service._sources(employer)]}
    if name == "employers":
        return service.employers()
    if name in {"company", "review"}:
        return service.company(args.id, include_related=args.related, refresh=name == "company")
    if name in {"alternatives", "workflow"}:
        return service.alternatives(args.id, include_related=args.related, only_alternatives=name == "alternatives")
    if name == "prepare":
        return service.prepare(args.opportunity)
    if name == "email-draft":
        result = service.alternatives(args.application)
        instruction = result.get("email_application")
        if not instruction:
            raise Conflict("The verified employer posting does not contain a reviewed email application instruction")
        return Liaison(store).prepare(args.application, args.contact, "email-application", requested_email=instruction["recipient"],
                                       instruction=instruction["instruction"], documents=tuple(args.approved_pdf))
    if name == "preferences":
        if args.file:
            value = Preferences.model_validate_json(read_bounded(args.file))
            store.set_private_setting("m8:preferences", value.model_dump(mode="json"))
        return service.preferences().model_dump(mode="json")
    if name == "watchlist":
        if args.add and args.remove:
            raise ValueError("Choose one watchlist operation")
        if args.add:
            return service.watch(args.add, args.every_minutes, tuple(args.role))
        if args.remove:
            with store.connect(write=True) as db:
                db.execute("DELETE FROM settings WHERE id=?", ("m8:watch:" + args.remove,))
        return store.private_settings("m8:watch:")
    if args.employer and not args.watch and not args.run_minutes:
        selected, proof = service.resolve(args.employer)
        return service.refresh(selected) if selected else proof
    if not args.watch or args.employer or not 0 <= args.run_minutes <= 720:
        raise ValueError("Choose one reviewed employer or opt into a bounded watchlist refresh")
    results = service.refresh_watches()
    stop_at = monotonic() + args.run_minutes * 60
    while monotonic() < stop_at and not store.stopped():
        sleep(min(30, max(0, stop_at - monotonic())))
        if not store.stopped():
            results.extend(service.refresh_watches())
    return results
