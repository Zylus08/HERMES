"""Loopback-only FastAPI entry point for HERMES Mission Control."""

import argparse
import hmac
import os
import secrets
import socket
import time
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Lock
from uuid import UUID

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import Field, ValidationError
from starlette.concurrency import run_in_threadpool

from .applicant_policy import BrowserBlocked
from .axon_capture import PORT, bounded_json, mount_capture, pairing_status
from .axon_extract import Route
from .live_contract import LiveBlocked
from .models import Model
from .nexus_services import NexusServices
from .privacy import redact, retention
from .security import RemoteUnavailable, sha256
from .store import Conflict, Store

COOKIE = "hermes_nexus"
SESSION_TTL = 8 * 60 * 60
UI = Path(__file__).with_name("nexus_ui")
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "connect-src 'self'; font-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
MAX_BODY = 12 * 1024 * 1024


class Bootstrap(Model):
    token: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")


class SessionVault:
    def __init__(self, token: str):
        self.bootstrap = sha256(token.encode())
        self.expiry = time.monotonic() + 180
        self.active: dict[str, tuple[str, float]] = {}
        self.lock = Lock()

    def open(self, token):
        with self.lock:
            if not self.bootstrap or time.monotonic() > self.expiry or not hmac.compare_digest(self.bootstrap, sha256(token.encode())):
                raise HTTPException(403, "Open a current HERMES launcher link")
            self.bootstrap = ""
            cookie, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            self.active[sha256(cookie.encode())] = csrf, time.monotonic() + SESSION_TTL
        return cookie, csrf

    def get(self, cookie):
        if not cookie or len(cookie) != 43:
            return None
        identity = sha256(cookie.encode())
        with self.lock:
            value = self.active.get(identity)
            if value and value[1] > time.monotonic():
                return value[0]
            self.active.pop(identity, None)
        return None

    def close(self, cookie):
        if cookie:
            with self.lock:
                self.active.pop(sha256(cookie.encode()), None)


def create_app(store: Store, token: str, *, services: NexusServices | None = None, port: int = PORT, shutdown=None):
    services = services or NexusServices(store)
    tasks, views = services.tasks, services.views
    host = f"127.0.0.1:{port}"
    site = "http://" + host
    vault = SessionVault(token)

    @asynccontextmanager
    async def lifespan(app):
        with store.worker(scope="nexus"):
            try:
                with store.worker():
                    services.applicant.recover()
                    services.liaison.recover()
            except Conflict:
                pass  # A CLI worker already owns recovery of its active execution ledger.
            tasks.start()
            try:
                yield
            finally:
                tasks.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    mount_capture(app, services.axon, port)

    @app.middleware("http")
    async def local_security(request, call_next):
        if request.headers.getlist("host") != [host]:
            response = JSONResponse({"detail": "Use the HERMES loopback address"}, status_code=421)
        else:
            response = await call_next(request)
        for name, value in (("Cache-Control", "no-store"), ("Content-Security-Policy", CSP),
                            ("X-Frame-Options", "DENY"), ("X-Content-Type-Options", "nosniff"),
                            ("Referrer-Policy", "no-referrer"), ("Cross-Origin-Resource-Policy", "same-origin"),
                            ("Permissions-Policy", "camera=(), microphone=(), geolocation=()")):
            response.headers[name] = value
        return response

    def same_origin(request, *, require_origin=False):
        origins = request.headers.getlist("origin")
        if (require_origin or origins) and origins != [site]:
            raise HTTPException(403, "Use the local HERMES dashboard")
        if request.headers.get("sec-fetch-site") not in {None, "same-origin", "none"}:
            raise HTTPException(403, "Cross-site requests are blocked")

    def session(request, *, write=False):
        same_origin(request, require_origin=write)
        csrf = vault.get(request.cookies.get(COOKIE))
        if not csrf:
            raise HTTPException(401, "Open HERMES from the Windows launcher")
        sent = request.headers.getlist("x-hermes-csrf")
        if write and (len(sent) != 1 or not sent[0].isascii() or not hmac.compare_digest(sent[0], csrf)):
            raise HTTPException(403, "The dashboard session could not verify this action")
        return csrf

    @app.exception_handler(ValidationError)
    @app.exception_handler(RequestValidationError)
    async def invalid(request, error):
        return JSONResponse({"detail": "Check the reviewed input fields",
                             "fields": [".".join(map(str, e["loc"])) for e in error.errors()][:12]}, status_code=422)

    @app.exception_handler(Conflict)
    @app.exception_handler(BrowserBlocked)
    @app.exception_handler(LiveBlocked)
    @app.exception_handler(RemoteUnavailable)
    @app.exception_handler(ValueError)
    async def conflict(request, error):
        return JSONResponse({"detail": redact(str(error))[:400]}, status_code=409)

    @app.get("/healthz")
    def available():
        return {"status": "running"}

    @app.post("/api/bootstrap")
    async def bootstrap(request: Request):
        same_origin(request, require_origin=True)
        params = Bootstrap.model_validate(await bounded_json(request, 512))
        cookie, csrf = vault.open(params.token)
        response = JSONResponse({"csrf": csrf})
        response.set_cookie(COOKIE, cookie, max_age=SESSION_TTL, httponly=True, samesite="strict", secure=True)
        return response

    @app.get("/api/session")
    def current_session(request: Request):
        return {"csrf": session(request)}

    @app.post("/api/logout")
    async def logout(request: Request):
        session(request, write=True)
        vault.close(request.cookies.get(COOKIE))
        response = JSONResponse({"ok": True})
        response.delete_cookie(COOKIE, httponly=True, secure=True, samesite="strict")
        return response

    @app.post("/api/shutdown")
    async def stop_server(request: Request):
        session(request, write=True)
        if shutdown is None:
            raise HTTPException(409, "Stop the process from its launcher")
        shutdown()
        return {"stopping": True}

    @app.get("/api/overview")
    def overview(request: Request):
        session(request)
        return views.metrics()

    @app.get("/api/opportunities")
    def opportunities(request: Request, route: Route | None = None, query: str = Query("", max_length=200),
                      offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=100),
                      sort: str = Query("latest", pattern=r"^(latest|oldest|employer|deadline|compatibility)$"),
                      awaiting: bool = False):
        session(request)
        allowed = {"employer", "role", "employment", "location", "source", "availability",
                   "eligibility", "capability", "deadline", "imported", "review", "minimum"}
        filters = {key: value for key, value in request.query_params.items() if key in allowed and 0 < len(value) <= 100}
        return services.axon.list(route=route, query=query, offset=offset, limit=limit, filters=filters, sort=sort, awaiting=awaiting)

    @app.get("/api/opportunity/{identity}")
    def opportunity(request: Request, identity: UUID):
        session(request)
        row = services.axon.detail(str(identity))
        source = services.axon.source(row["source"])["source"]
        identity = row["application"]
        if identity and (row["reviewed"] or {}).get("application_ledger") == "applicant_jobs":
            row["application_detail"] = services.applicant.review(identity)["checklist"]
        return {**row, "source_record": source}

    @app.get("/api/source/{identity}/original")
    def original(request: Request, identity: UUID):
        session(request)
        source, data = services.axon.original(str(identity))
        safe_name = "source-evidence" + (Path(source["filename"]).suffix if source["filename"] else ".json")
        return Response(data, media_type="application/octet-stream",
                        headers={"Content-Disposition": f'attachment; filename="{safe_name}"'})

    @app.get("/api/applications")
    def applications(request: Request, query: str = Query("", max_length=200), offset: int = Query(0, ge=0),
                     state: str = Query("", max_length=80)):
        session(request)
        rows = [row for row in views.applications() if (not state or state == row["state"])
                and query.casefold() in f'{row["employer"]} {row["role"]} {row["state"]}'.casefold()]
        return {"items": rows[offset:offset + 30], "total": len(rows)}

    @app.get("/api/application/{identity}")
    def application(request: Request, identity: UUID):
        session(request)
        key = str(identity)
        result = services.applicant.review(key)
        result.update({"report": services.applicant.report(key), "recruitment": services.sentinel.lifecycle(key),
                       "authorization": services.applicant.authorization(key)})
        return result

    @app.get("/api/application/{identity}/resume")
    def resume(request: Request, identity: UUID):
        session(request)
        return Response(services.resume_bytes(str(identity)), media_type="application/pdf",
                        headers={"Content-Disposition": 'attachment; filename="approved-resume.pdf"'})

    @app.get("/api/interventions")
    def interventions(request: Request):
        session(request)
        return views.interventions()

    @app.get("/api/candidate")
    def candidate(request: Request):
        session(request)
        return views.candidate()

    @app.get("/api/communications")
    def communications(request: Request):
        session(request)
        return views.communications()

    @app.get("/api/draft/{identity}")
    def draft(request: Request, identity: str):
        session(request)
        return services.liaison.review(identity, services.draft_account(identity))

    @app.get("/api/discovery")
    def discovery(request: Request):
        session(request)
        return {"employers": services.hunter.employers(), "watches": store.private_settings("m8:watch:"),
                "preferences": services.hunter.preferences(),
                "cache": [dict((key, value) for key, value in record.items() if key != "records")
                          for record in store.private_settings("m8:feed:")]}

    @app.get("/api/deadlines")
    def deadlines(request: Request):
        session(request)
        return views.deadlines()

    @app.get("/api/calendar.ics")
    def calendar(request: Request):
        session(request)
        return Response(services.calendar(), media_type="text/calendar",
                        headers={"Content-Disposition": 'attachment; filename="hermes-deadlines.ics"'})

    @app.get("/api/settings")
    def settings(request: Request):
        session(request)
        return {**views.health(), "pairing": pairing_status(store), "retention": retention(store),
                "preferences": services.hunter.preferences(),
                "provider_probe": store.private_setting("nexus:provider-probe"), "browser_permissions": services.applicant.permissions()}

    @app.get("/api/tasks")
    def history(request: Request):
        session(request)
        return tasks.history()

    @app.get("/api/task/{identity}")
    def task(request: Request, identity: UUID):
        session(request)
        return tasks.get(str(identity))

    @app.post("/api/action/{action}")
    async def action_request(request: Request, action: str):
        session(request, write=True)
        payload = await bounded_json(request, MAX_BODY)
        result = await run_in_threadpool(services.start_action, action, payload)
        return JSONResponse(jsonable_encoder(result), status_code=202 if "task" in result else 200)

    if (UI / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=UI / "assets"), name="assets")

    @app.get("/")
    def index():
        if not (UI / "index.html").is_file():
            return Response("NEXUS production assets are missing. Build the frontend first.", status_code=503)
        return FileResponse(UI / "index.html", media_type="text/html")

    return app


def main():
    import uvicorn

    parser = argparse.ArgumentParser(description="Launch the private HERMES dashboard")
    default = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "HERMES" / "hermes.sqlite3"
    parser.add_argument("--db", type=Path, default=Path(os.environ.get("HERMES_DB", default)))
    parser.add_argument("--no-open", action="store_true")
    args = parser.parse_args()
    token = secrets.token_urlsafe(32)
    store = Store(args.db)
    server = None

    def halt():
        server.should_exit = True

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as local:
        if os.name == "nt":
            local.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            local.bind(("127.0.0.1", PORT))
        except OSError as exc:
            parser.exit(1, f"Port {PORT} is busy. Close the existing HERMES server before restarting.\n")
        local.listen()
        app = create_app(store, token, shutdown=halt)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, access_log=False,
                                               proxy_headers=False, timeout_graceful_shutdown=6, server_header=False, ws="none"))
        url = f"http://127.0.0.1:{PORT}/#open={token}"
        print(f"HERMES is listening at http://127.0.0.1:{PORT}/. Press Ctrl+C to shut down.", flush=True)
        if args.no_open or not webbrowser.open(url):
            print(f"Open this one-use link within three minutes: {url}", flush=True)
        server.run(sockets=[local])


if __name__ == "__main__":
    main()
