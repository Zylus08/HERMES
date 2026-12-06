import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import UUID

from pydantic import ValidationError

from .candidate import read_bounded
from .engine import Engine
from .ingestion import read_urls
from .mock_portal import ORIGIN, seed_profile
from .models import CandidateProfile, Mode, Role, StandingGrant, State, Weights
from .store import Conflict, Store


def output(value: object) -> None:
    print(json.dumps(value, ensure_ascii=True, indent=2, default=str))


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="hermes", description="Local HERMES career application engine")
    default = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "HERMES" / "hermes.sqlite3"
    top.add_argument("--db", type=Path, default=Path(os.environ.get("HERMES_DB", default)))
    top.add_argument("--channel", choices=("chrome", "msedge", "chromium"), default="chrome")
    sub = top.add_subparsers(dest="command", required=True)
    add = sub.add_parser("enqueue", help="Queue URLs, multiline text, and/or URL files")
    add.add_argument("urls", nargs="*")
    add.add_argument("--file", type=Path, action="append", default=[])
    add.add_argument("--clipboard", action="store_true")
    add.add_argument("--mode", type=Mode, choices=list(Mode), default=Mode.SUPERVISED)
    add.add_argument("--batch", type=UUID)
    run = sub.add_parser("run", help="Process the queue or one application")
    run.add_argument("id", nargs="?", type=UUID)
    run.add_argument("--weights", type=Path)
    sub.add_parser("list", help="List applications")
    for action in ("show", "review", "intervention", "approve", "resume", "cancel", "reconcile", "revoke", "show-stage"):
        sub.add_parser(action).add_argument("id", type=UUID)
    sub.add_parser("stop", help="Pause execution and block new submission requests")
    sub.add_parser("start", help="Clear the emergency stop")
    for action in ("grant", "stage", "import-profile", "register-resume"):
        item = sub.add_parser(action)
        item.add_argument("path", type=Path)
        if action == "register-resume":
            item.add_argument("--label", required=True)
            item.add_argument("--role", action="append", required=True, type=Role, choices=list(Role))
    sub.add_parser("show-profile", help="Display the current reviewed profile and its private values")
    sub.add_parser("profile-schema", help="Display the JSON schema for candidate profile imports")
    demo = sub.add_parser("demo", help="Execute three synthetic supervised ATS applications")
    demo.add_argument("--approve-mock", action="store_true", help="Authorize only the demo fixture submissions")
    return top


def dispatch(args: argparse.Namespace, store: Store) -> object:
    channel = None if args.channel == "chromium" else args.channel
    command = args.command
    if command == "enqueue":
        sources = [url for entry in args.urls for url in entry.splitlines() if url.strip()]
        for file in args.file:
            sources.extend(read_urls(file))
        if args.clipboard:
            clipboard = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                                        "[Console]::OutputEncoding = [Text.Encoding]::UTF8; Get-Clipboard -Raw"],
                                       check=True, capture_output=True, encoding="utf-8", timeout=10).stdout
            sources.extend(clipboard.splitlines())
        return store.queue([url for url in sources if url.strip()], args.mode, args.batch)
    if command == "run":
        weights = Weights.model_validate_json(read_bounded(args.weights)) if args.weights else None
        app = str(args.id) if args.id else None
        if app:
            store.get(app)
        return Engine(store, channel, weights).run(app)
    if command == "list":
        return store.applications()
    if command == "stop" or command == "start":
        store.stop(command == "stop")
        return {"emergency_stop": command == "stop"}
    if command == "grant":
        return {"grant": store.add_grant(StandingGrant.model_validate_json(read_bounded(args.path)))}
    if command == "stage":
        return {"staged": store.stage(args.path)}
    if command == "show-profile":
        return store.profile().model_dump(mode="json")
    if command == "profile-schema":
        return CandidateProfile.model_json_schema()
    if command == "import-profile":
        profile = CandidateProfile.model_validate_json(read_bounded(args.path))
        if profile.synthetic:
            raise Conflict("Synthetic profile imports are unavailable")
        return {"revision": store.save_profile(profile).revision}
    if command == "register-resume":
        return store.register_resume(args.label, tuple(args.role), read_bounded(args.path)).model_dump(mode="json")
    if command == "demo":
        seed_profile(store)
        items = store.queue([f"{ORIGIN}/greenhouse/standard", f"{ORIGIN}/lever/multi-step", f"{ORIGIN}/ashby/dynamic"], Mode.SUPERVISED)
        for item in items:
            app = item["id"]
            Engine(store, channel).run(app)
            if args.approve_mock and store.get(app)["state"] == State.APPROVAL_REQUIRED:
                store.approve(app)
                Engine(store, channel).run(app)
        return [store.get(item["id"]) for item in items]
    app = str(args.id)
    match command:
        case "show":
            return store.get(app)
        case "review":
            return store.review(app).model_dump(mode="json")
        case "intervention":
            return store.intervention(app)
        case "show-stage":
            return store.staged(app)
        case "approve":
            return {"grant": store.approve(app)}
        case "revoke":
            store.revoke(app)
            return {"revoked": app}
        case "resume":
            store.resume(app)
        case "cancel":
            store.move(app, State.CANCELLED, "operator-cancelled")
        case "reconcile":
            store.verify(app)
    return store.get(app)


def main() -> None:
    args = parser().parse_args()
    try:
        output(dispatch(args, Store(args.db)))
    except ValidationError as exc:
        print(f"Invalid input ({exc.error_count()} schema errors)", file=sys.stderr)
        raise SystemExit(2) from None
    except (OSError, subprocess.SubprocessError):
        print("Local input or runtime prerequisite is unavailable", file=sys.stderr)
        raise SystemExit(2) from None
    except (Conflict, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
