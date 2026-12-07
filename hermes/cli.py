import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from playwright.sync_api import Error as BrowserError, Page
from pydantic import ValidationError

from .candidate import read_bounded
from . import applicant_cli, axon_cli, career_cli, communication_cli, discovery_cli
from .applicant_policy import BrowserBlocked
from .engine import Engine
from .fixtures_m4 import fixture_case, seed_m4_profile
from .generic_operator import BrowserLimits
from .ingestion import read_urls
from .live import LiveEngine
from .live_contract import LiveBlocked, Scope, WRITES
from .live_ledger import LiveLedger
from . import operations
from .mock_portal import ORIGIN, seed_profile
from .models import CandidateProfile, Mode, Role, ScreeningAnswer, StandingGrant, State, Weights
from .pilot import readiness
from .provider import ProviderConfig
from .provider_setup import config_for
from .privacy import redact
from .resolver import resolve
from .security import MOCK_HOST, RemoteUnavailable, UnsafeURL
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
    add.add_argument("--mode", type=Mode, choices=list(Mode))
    add.add_argument("--batch", type=UUID)
    add.add_argument("--scope", type=Scope, choices=list(Scope))
    add.add_argument("--resolve", action="store_true", help="Resolve public redirect and landing links using credentialless GETs")
    for name in ("run", "prepare", "submit"):
        run = sub.add_parser(name, help={"run": "Process the queue", "prepare": "Prepare an application without requesting submission",
                                         "submit": "Execute one already-authorized application"}[name])
        run.add_argument("id", nargs="?", type=UUID)
        run.add_argument("--batch", type=UUID)
        run.add_argument("--live", action="store_true")
        run.add_argument("--weights", type=Path)
        run.add_argument("--provider", type=Path)
        run.add_argument("--configured-provider", action="store_true")
        run.add_argument("--semantic", action="store_true")
        run.add_argument("--limits", type=Path)
        run.add_argument("--interactive", action="store_true")
        run.add_argument("--review-seconds", type=int, choices=range(0, 121), default=0, metavar="0..120")
    sub.add_parser("list", help="List applications")
    for action in ("show", "review", "inspect", "intervention", "approve", "resume", "cancel", "reconcile", "revoke", "show-stage", "revoke-session", "usage"):
        workflow = sub.add_parser(action)
        workflow.add_argument("id", nargs="?" if action in {"review", "approve"} else None, type=UUID)
        if action in {"show", "review", "approve", "reconcile", "revoke"}:
            workflow.add_argument("--live", action="store_true")
        if action in {"review", "approve"}:
            workflow.add_argument("--batch", type=UUID)
        if action == "approve":
            workflow.add_argument("--manifest", action="append", default=[])
            workflow.add_argument("--confirm-live", choices=("ALLOW-LIVE-TRANSFER-AND-SUBMIT",))
            workflow.add_argument("--max-count", type=int)
            workflow.add_argument("--minimum-score", type=float)
            workflow.add_argument("--minutes", type=int, default=30)
            workflow.add_argument("--category", action="append", default=[])
    correction = sub.add_parser("record-answer", help="Review and record a job-scoped correction for an unresolved fixture question")
    correction.add_argument("id", type=UUID)
    correction.add_argument("path", type=Path)
    pilot = sub.add_parser("pilot-check", help="Check a genuine listing and preview the permitted manual handoff")
    pilot.add_argument("url")
    pilot.add_argument("--role", type=Role, choices=list(Role))
    handoff = sub.add_parser("pilot-handoff", help="Resolve the official applicant URL for manual use")
    handoff.add_argument("url")
    handoff.add_argument("--open", action="store_true", help="Open the official applicant page in your normal browser")
    sub.add_parser("provider-schema", help="Display the provider configuration schema")
    sub.add_parser("stop", help="Pause execution and block new submission requests")
    sub.add_parser("start", help="Clear the emergency stop")
    for action in ("grant", "stage", "import-profile", "register-resume"):
        item = sub.add_parser(action)
        item.add_argument("path", type=Path)
        if action == "register-resume":
            item.add_argument("--label", required=True)
            item.add_argument("--role", action="append", required=True, type=Role, choices=list(Role))
    sub.add_parser("show-profile", help="Display the current reviewed profile and its private values")
    sub.add_parser("m4-profile", help="Initialize and show only the fictional M4 candidate data")
    fixture = sub.add_parser("m4-seed", help="Queue the generic supervised mock cases")
    fixture.add_argument("--run-id", type=int, default=1)
    sub.add_parser("profile-schema", help="Display the JSON schema for candidate profile imports")
    demo = sub.add_parser("demo", help="Execute three synthetic supervised ATS applications")
    demo.add_argument("--approve-mock", action="store_true", help="Authorize only the demo fixture submissions")
    operations.parser(sub)
    applicant_cli.parser(sub)
    career_cli.parser(sub)
    communication_cli.parser(sub)
    discovery_cli.parser(sub)
    axon_cli.parser(sub)
    return top


def dispatch(args: argparse.Namespace, store: Store) -> object:
    channel = None if args.channel == "chromium" else args.channel
    command = args.command
    if command == "applicant":
        return applicant_cli.dispatch(args, store)
    if command in career_cli.NAMES:
        return career_cli.dispatch(args, store)
    if command in communication_cli.NAMES:
        return communication_cli.dispatch(args, store)
    if command == "discover":
        return discovery_cli.dispatch(args, store)
    if command == "axon":
        return axon_cli.dispatch(args, store)
    if command in operations.NAMES:
        return operations.dispatch(args, store)
    if command == "enqueue":
        sources = [url for entry in args.urls for url in entry.splitlines() if url.strip()]
        for file in args.file:
            sources.extend(read_urls(file))
        if args.clipboard:
            clipboard = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                                        "[Console]::OutputEncoding = [Text.Encoding]::UTF8; Get-Clipboard -Raw"],
                                       check=True, capture_output=True, encoding="utf-8", timeout=10).stdout
            sources.extend(clipboard.splitlines())
        urls = [url for url in sources if url.strip()]
        if args.scope in WRITES | {Scope.LIVE_PREPARE}:
            if args.resolve:
                raise ValueError("Resolve first and enroll exact tenant URLs before selecting a write-capable scope")
            return LiveLedger(store).enqueue(urls, args.scope, args.batch)
        if args.scope == Scope.MOCK and any(urlsplit(url).hostname != MOCK_HOST for url in urls):
            raise ValueError("Mock scope accepts only the synthetic fixture host")
        if args.scope == Scope.LIVE_READ_ONLY and any(urlsplit(url).hostname == MOCK_HOST for url in urls):
            raise ValueError("Read-only live scope accepts only public posting links")
        stored = store.private_setting("owner-preferences") or {}
        mode = args.mode or Mode(stored.get("mode", Mode.SUPERVISED))
        if not args.resolve:
            return store.queue(urls, mode, args.batch)
        found, rejected = [], []
        for item in urls:
            try:
                resolved = resolve(item)
                if resolved.official_url:
                    found.append(resolved.official_url)
                else:
                    rejected.append({"result": "unresolved", "state": resolved.state, "reason": resolved.reason})
            except (UnsafeURL, RemoteUnavailable) as error:
                rejected.append({"result": "blocked", "reason": str(error)})
        return [*(store.queue(found, mode, args.batch) if found else []), *rejected]
    if command in {"run", "prepare", "submit"}:
        if args.live or args.batch:
            if command == "run" or args.interactive or args.weights or args.provider or args.configured_provider:
                raise ValueError("Use prepare or execute for the static live path; browser and provider options apply to mock execution")
            app, batch = operations.single_or_batch(args)
            return LiveEngine(LiveLedger(store)).run(app=app, batch=batch, submit=command == "submit")
        if command != "run" and not args.id:
            raise ValueError("Choose an application ID or live batch")
        weights = Weights.model_validate_json(read_bounded(args.weights)) if args.weights else None
        provider = ProviderConfig.model_validate_json(read_bounded(args.provider)) if args.provider else config_for(store) if args.configured_provider else None
        limits = BrowserLimits.model_validate_json(read_bounded(args.limits)) if args.limits else None
        app = str(args.id) if args.id else None
        row = store.get(app) if app else None
        if args.interactive and (not row or urlsplit(row["url"]).hostname != MOCK_HOST or not fixture_case(row["url"])):
            raise Conflict("Interactive automation is available for one named M4 fixture")
        if command in {"prepare", "submit"} and row and urlsplit(row["url"]).hostname != MOCK_HOST:
            raise Conflict("Live form automation is blocked. Use pilot-check or pilot-handoff for genuine links")
        if command == "submit" and row and (row["state"] != State.QUEUED or row["reason"] != "approval-recorded"):
            raise Conflict("Approve the prepared supervised application before invoking submit")
        if command == "prepare" and app and row and row["state"] in {State.BLOCKED, State.AUTHENTICATION_REQUIRED,
                State.HUMAN_INPUT_REQUIRED, State.APPROVAL_REQUIRED, State.FORM_COMPLETED}:
            store.resume(app)
        return Engine(store, channel, weights, semantic=args.semantic, provider_config=provider, limits=limits,
                      headless=not args.interactive, challenge=interactive_challenge if args.interactive else None,
                      review_seconds=args.review_seconds, prepare_only=command == "prepare").run(app)
    if command == "pilot-check":
        return readiness(store, args.url, args.role)
    if command == "pilot-handoff":
        import webbrowser

        result = readiness(store, args.url)
        if args.open:
            if not result["handoff_url"]:
                raise Conflict("A current public applicant URL was not verified")
            result["opened"] = webbrowser.open(result["handoff_url"])
        return result
    if command == "provider-schema":
        return ProviderConfig.model_json_schema()
    if command == "m4-profile":
        return seed_m4_profile(store).model_dump(mode="json")
    if command == "m4-seed":
        seed_m4_profile(store)
        platforms = ("greenhouse", "lever", "ashby")
        return store.queue([f"{ORIGIN}/{platforms[index % 3]}/m4-{index:02d}-{args.run_id}" for index in (0, 7, 11, 20, 27, 31, 35)], Mode.SUPERVISED)
    if command == "list":
        return [*store.applications(), *LiveLedger(store).list()]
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
            demo_id = item["id"]
            Engine(store, channel).run(demo_id)
            if args.approve_mock and store.get(demo_id)["state"] == State.APPROVAL_REQUIRED:
                store.approve(demo_id)
                Engine(store, channel).run(demo_id)
        return [store.get(item["id"]) for item in items]
    if command in {"review", "approve"} and (args.live or args.batch):
        if command == "approve":
            return operations.approve_live(store, args)
        ledger = LiveLedger(store)
        app, batch = operations.single_or_batch(args)
        return [{"application": row, "prepared": ledger.review(row["id"]).model_dump(mode="json") if row["manifest"] else None}
                for row in ledger.list(batch, app)]
    if command in {"show", "reconcile", "revoke"} and args.live:
        ledger = LiveLedger(store)
        identity = str(args.id)
        if command == "revoke":
            ledger.revoke_grant(identity)
            return {"revoked_live_grant": identity}
        if command == "reconcile":
            with store.worker():
                ledger.recover()
        return ledger.report(identity)
    if args.id is None:
        raise ValueError("Choose an application ID or --batch")
    app = str(args.id)
    if command in {"resume", "cancel"}:
        ledger = LiveLedger(store)
        if ledger.list(app=app):
            ledger.operator_state(app, cancel=command == "cancel")
            return ledger.report(app)
    match command:
        case "show":
            return store.get(app)
        case "review":
            return store.review(app).model_dump(mode="json")
        case "inspect":
            return {"application": store.get(app), "controls": [json.loads(value) for value in store.review(app).fields]}
        case "record-answer":
            return {"revision": store.record_screening_answer(app, ScreeningAnswer.model_validate_json(read_bounded(args.path)))}
        case "usage":
            return store.private_setting(f"m4-usage:{app}") or {"calls": 0, "input_tokens": 0, "output_tokens": 0}
        case "revoke-session":
            store.revoke_session(app)
            return {"revoked_session": app}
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


def interactive_challenge(page: Page, kind: str) -> bool:
    print(f"Complete the simulated {kind} challenge in Chromium. The window waits for up to 120 seconds.", file=sys.stderr)
    try:
        page.wait_for_url("**/owner-session", wait_until="load", timeout=120_000)
        return True
    except BrowserError:
        return False


def main() -> None:
    args = parser().parse_args()
    try:
        result = dispatch(args, Store(args.db))
        if getattr(args, "applicant_command", None) == "packet" and isinstance(result, str):
            print(result)
        else:
            output(result)
    except ValidationError as exc:
        print(f"Invalid input ({exc.error_count()} schema errors)", file=sys.stderr)
        raise SystemExit(2) from None
    except (OSError, subprocess.SubprocessError):
        print("Local input or runtime prerequisite is unavailable", file=sys.stderr)
        raise SystemExit(2) from None
    except (EOFError, KeyboardInterrupt):
        print("Operator input ended before completion", file=sys.stderr)
        raise SystemExit(2) from None
    except (Conflict, ValueError, BrowserBlocked, LiveBlocked, RemoteUnavailable) as exc:
        print(redact(str(exc)), file=sys.stderr)
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
