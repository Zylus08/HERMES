"""CLI orchestration around explicit live and privacy commands."""

import argparse
import re
from datetime import timedelta
from pathlib import Path
from uuid import UUID
from urllib.parse import urlsplit

from .adapters import ADAPTERS
from .applicant_ledger import ApplicantLedger
from .candidate import read_bounded
from .live import LiveEngine
from .live_contract import Capability, LiveBlocked, OwnerPolicy, Scope
from .live_ledger import LiveLedger
from .models import Category, State, utcnow
from .onboarding import readiness_report, setup
from .privacy import delete_owner_data, inspect_log, prune, retention
from .provider_setup import config_for, configure, probe_provider, public_config
from .resolver import resolve
from .security import MOCK_HOST, RemoteUnavailable, UnsafeURL
from .screening import inbox
from .store import Store


def parser(sub) -> None:
    sub.add_parser("setup", help="Review owner facts, documents and preferences interactively")
    sub.add_parser("profile-readiness", help="Show owner profile readiness without displaying fact values")
    link = sub.add_parser("resolve", help="Resolve a public posting link without candidate data")
    link.add_argument("url")
    preflight = sub.add_parser("preflight", help="Inspect one batch without transferring candidate data")
    preflight.add_argument("--batch", type=UUID, required=True)
    execute = sub.add_parser("execute", help="Execute a live application or batch with existing approval")
    execute.add_argument("id", nargs="?", type=UUID)
    execute.add_argument("--batch", type=UUID)
    report = sub.add_parser("report", help="Report a live application or batch and its receipt evidence")
    report.add_argument("id", nargs="?", type=UUID)
    report.add_argument("--batch", type=UUID)
    interventions = sub.add_parser("interventions", help="Show blocked applications and outstanding human decisions")
    interventions.add_argument("--screening", action="store_true", help="Group private contextual screening interventions")
    capability = sub.add_parser("live-capability", help="Manage explicitly documented tenant permissions")
    cap_sub = capability.add_subparsers(dest="operation", required=True)
    cap_sub.add_parser("schema")
    cap_sub.add_parser("list")
    register = cap_sub.add_parser("register")
    register.add_argument("path", type=Path)
    register.add_argument("--confirm", required=True, choices=("PERMISSION-REVIEWED",))
    cap_sub.add_parser("revoke").add_argument("id")
    scope = sub.add_parser("live-scope", help="Change an unattempted live application scope and invalidate earlier approval")
    scope.add_argument("id", type=UUID)
    scope.add_argument("scope", type=Scope, choices=[Scope.LIVE_PREPARE, Scope.LIVE_SUPERVISED_SUBMIT, Scope.LIVE_BATCH_AUTHORIZED])
    provider = sub.add_parser("provider", help="Configure and diagnose the optional classification provider")
    provider_sub = provider.add_subparsers(dest="operation", required=True)
    provider_sub.add_parser("configure")
    provider_sub.add_parser("show")
    provider_sub.add_parser("test").add_argument("--network", action="store_true")
    security = sub.add_parser("privacy", help="Inspect diagnostics or manage private live data")
    private = security.add_subparsers(dest="operation", required=True)
    private.add_parser("retention").add_argument("--days", type=int)
    private.add_parser("prune")
    private.add_parser("inspect-log").add_argument("path", type=Path)
    private.add_parser("delete-owner-data").add_argument("--confirm", required=True, choices=("DELETE-OWNER-DATA",))


NAMES = {"setup", "profile-readiness", "resolve", "preflight", "execute", "report", "interventions", "live-capability", "live-scope", "provider", "privacy"}
INTERVENTIONS = {State.BLOCKED, State.UNSUPPORTED, State.AUTHENTICATION_REQUIRED, State.HUMAN_INPUT_REQUIRED,
                 State.APPROVAL_REQUIRED, State.SUBMISSION_AMBIGUOUS, State.SUBMITTED_UNVERIFIED, State.FAILED_RETRYABLE}


def single_or_batch(args: argparse.Namespace) -> tuple[str | None, str | None]:
    identity = str(args.id) if getattr(args, "id", None) else None
    batch = str(args.batch) if getattr(args, "batch", None) else None
    if (identity is None) == (batch is None):
        raise ValueError("Choose exactly one application ID or --batch")
    return identity, batch


def preflight(store: Store, batch: str) -> list[dict]:
    live = LiveLedger(store)
    results = []
    for row in live.list(batch):
        try:
            _, cap = live.context(row["id"])
            cap.check(Scope(row["scope"]))
            results.append({**row, "permission_reference_present": bool(cap.permission_reference),
                            "data_transfer_admitted": False, "owner_grant_required": True})
        except LiveBlocked as error:
            results.append({**row, "state": State.BLOCKED, "reason": str(error)})
    for row in store.applications():
        if row["batch"] != batch:
            continue
        if urlsplit(row["url"]).hostname == MOCK_HOST:
            results.append({**row, "scope": Scope.MOCK})
        else:
            try:
                resolved = resolve(row["url"])
                result = {**row, "scope": Scope.LIVE_READ_ONLY, "resolution": resolved.model_dump(mode="json")}
                if resolved.platform and resolved.official_url:
                    job = ADAPTERS[resolved.platform].lookup(resolved.official_url)
                    result["job"] = {"title": job.role, "employer": job.employer, "availability": job.availability,
                                     "job_key": job.key, "applicant_url": job.apply_url or job.url}
                results.append(result)
            except (UnsafeURL, RemoteUnavailable) as error:
                results.append({**row, "scope": Scope.LIVE_READ_ONLY, "reason": str(error), "state": State.BLOCKED})
    return results


def approve_live(store: Store, args: argparse.Namespace) -> dict:
    ledger = LiveLedger(store)
    app, batch = single_or_batch(args)
    if args.confirm_live != "ALLOW-LIVE-TRANSFER-AND-SUBMIT":
        raise LiveBlocked("Live approval requires explicit consent to transfer candidate answers and résumé and submit them")
    if app:
        digest = args.manifest[0] if len(args.manifest) == 1 else ""
        return {"grant": ledger.approve(app, digest), "app": app}
    if not batch or not args.max_count or args.minimum_score is None or not 1 <= args.minutes <= 1440:
        raise ValueError("Batch approval requires --max-count, --minimum-score and a duration of 1–1440 minutes")
    reviewed = {}
    for item in args.manifest:
        key, sep, digest = item.partition("=")
        if not sep or not re.fullmatch(r"[a-f0-9]{64}", digest) or str(UUID(key)) != key:
            raise ValueError("Batch manifests use --manifest APPLICATION_UUID=SHA256")
        reviewed[key] = digest
    if not reviewed:
        raise ValueError("Provide each explicitly reviewed batch manifest")
    manifests = [ledger.review(key) for key in reviewed]
    if not args.category:
        raise ValueError("Choose the permitted answer categories through --category")
    policy = OwnerPolicy(batch=UUID(batch), destinations=frozenset(item.destination for item in manifests),
                         roles=frozenset(item.job.category for item in manifests if item.job.category is not None),
                         candidate_revision=store.profile().revision, resumes=frozenset(item.resume_id for item in manifests),
                         categories=frozenset(Category(value) for value in args.category), minimum_score=args.minimum_score,
                         max_count=args.max_count, expires_at=utcnow() + timedelta(minutes=args.minutes),
                         allow_data_transfer=True, allow_submission=True)
    return ledger.approve_batch(policy, reviewed)


def dispatch(args: argparse.Namespace, store: Store) -> object:
    command = args.command
    if command == "setup":
        return setup(store)
    if command == "profile-readiness":
        return readiness_report(store)
    if command == "resolve":
        return resolve(args.url).model_dump(mode="json")
    if command == "preflight":
        return preflight(store, str(args.batch))
    if command == "provider":
        if args.operation == "configure":
            return configure(store)
        config = config_for(store)
        return probe_provider(config, network=args.network) if args.operation == "test" else public_config(config)
    if command == "privacy":
        match args.operation:
            case "retention":
                return retention(store, args.days)
            case "prune":
                return prune(store)
            case "inspect-log":
                return inspect_log(args.path)
            case "delete-owner-data":
                return delete_owner_data(store)
    ledger = LiveLedger(store)
    if command == "live-capability":
        match args.operation:
            case "schema":
                return Capability.model_json_schema()
            case "list":
                return ledger.capabilities()
            case "register":
                cap = Capability.model_validate_json(read_bounded(args.path))
                ledger.register(cap)
                return {"registered": cap.id, "job_key": cap.job_key, "expires_at": cap.expires_at}
            case "revoke":
                ledger.revoke_capability(args.id)
                return {"revoked_capability": args.id}
    if command == "live-scope":
        ledger.change_scope(str(args.id), args.scope)
        return ledger.get(str(args.id))
    if command == "interventions":
        if args.screening:
            return inbox(store)
        return [row for row in (*store.applications(), *ledger.list()) if row["state"] in INTERVENTIONS]
    app, batch = single_or_batch(args)
    if command == "execute":
        return LiveEngine(ledger).run(app=app, batch=batch, submit=True)
    native = ApplicantLedger(store)
    return [*(ledger.report(row["id"]) for row in ledger.list(batch, app)),
            *(native.report(row["id"]) for row in native.rows(batch, app))]
