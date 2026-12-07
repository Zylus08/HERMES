"""Local AXON command-line entry points."""

import base64
import subprocess
from pathlib import Path
from uuid import UUID

from .axon import Axon, Review, SourceInput
from .axon_capture import PORT, mount_capture, pair, pairing_status, revoke
from .axon_extract import Kind, Route
from .axon_social import read_post
from .candidate import read_bounded


def parser(sub):
    axon = sub.add_parser("axon", help="Preview and review opportunity evidence")
    commands = axon.add_subparsers(dest="axon_command", required=True)
    stage = commands.add_parser("stage")
    stage.add_argument("text", nargs="*")
    stage.add_argument("--kind", type=Kind, choices=list(Kind), default=Kind.TEXT)
    stage.add_argument("--source")
    stage.add_argument("--file", type=Path)
    stage.add_argument("--clipboard", action="store_true")
    for name in ("source", "detail"):
        commands.add_parser(name).add_argument("id", type=UUID)
    listing = commands.add_parser("list")
    listing.add_argument("--route", type=Route, choices=list(Route))
    listing.add_argument("--query", default="")
    commands.add_parser("commit").add_argument("review", type=Path)
    commands.add_parser("x-post").add_argument("url")
    outreach = commands.add_parser("outreach")
    outreach.add_argument("id", type=UUID)
    outreach.add_argument("--verified-recipient")
    outreach.add_argument("--document", type=Path, action="append", default=[])
    commands.add_parser("pair").add_argument("--minutes", type=int, default=60)
    commands.add_parser("revoke")
    commands.add_parser("status")
    commands.add_parser("serve-capture")


def dispatch(args, store):
    service = Axon(store)
    match args.axon_command:
        case "stage":
            body, kind = "\n".join(args.text), args.kind
            if args.clipboard:
                body = subprocess.check_output(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                                               "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-Clipboard -Raw"],
                                               timeout=8).decode("utf-8-sig")
                kind = Kind.CLIPBOARD
            data, name = None, None
            if args.file:
                data = base64.b64encode(read_bounded(args.file)).decode()
                name = args.file.name
                kind = Kind.SCREENSHOT if args.file.suffix.lower() in {".png", ".jpg", ".jpeg"} else Kind.DOCUMENT
            return service.stage(SourceInput(text=body, kind=kind, source_url=args.source, filename=name, data=data))
        case "source":
            return service.source(str(args.id))
        case "detail":
            return service.detail(str(args.id))
        case "list":
            return service.list(route=args.route, query=args.query)
        case "commit":
            from pydantic import TypeAdapter

            return service.commit(TypeAdapter(list[Review]).validate_json(read_bounded(args.review)))
        case "x-post":
            return read_post(service, args.url)
        case "outreach":
            return service.outreach(str(args.id), address=args.verified_recipient, documents=tuple(args.document))
        case "pair":
            return pair(store, args.minutes)
        case "revoke":
            revoke(store)
            return {"paired": False}
        case "status":
            return pairing_status(store)
        case "serve-capture":
            import uvicorn
            from fastapi import FastAPI

            app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
            mount_capture(app, service)
            uvicorn.run(app, host="127.0.0.1", port=PORT, access_log=False)
            return {"stopped": True}
