"""Write-only capture capability scoped to the unpacked HERMES extension."""

import hmac
import json
import secrets
from datetime import datetime, timedelta

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import Field, ValidationError
from starlette.concurrency import run_in_threadpool

from .axon import Axon, SourceInput
from .axon_extract import Kind
from .models import Model, utcnow
from .security import sha256
from .store import Store

PORT = 8765
EXTENSION_ID = "cbnnpneeajaolfipjamkablmngkekfci"
ORIGIN = f"chrome-extension://{EXTENSION_ID}"
PAIRING = "m9:capture-pairing"
MAX_CAPTURE = 512_000
HEADERS = {"Access-Control-Allow-Origin": ORIGIN, "Vary": "Origin", "Cache-Control": "no-store"}


class Capture(Model):
    source_url: str = Field(min_length=1, max_length=4096)
    text: str = Field(default="", max_length=50_000, repr=False)
    links: tuple[str, ...] = Field(default=(), max_length=40)


def pair(store: Store, minutes: int = 60) -> dict:
    if not 5 <= minutes <= 720:
        raise ValueError("Pairing lasts between 5 and 720 minutes")
    token = secrets.token_urlsafe(32)
    expires = (utcnow() + timedelta(minutes=minutes)).isoformat()
    store.set_private_setting(PAIRING, {"digest": sha256(token.encode()), "expires": expires})
    return {"token": token, "expires": expires, "extension": EXTENSION_ID}


def revoke(store: Store) -> None:
    store.set_private_setting(PAIRING, {})


def pairing_status(store: Store) -> dict:
    entry = store.private_setting(PAIRING) or {}
    expires = entry.get("expires")
    return {"paired": bool(expires and datetime.fromisoformat(expires) > utcnow()), "expires": expires}


async def bounded_json(request: Request, maximum: int):
    lengths = request.headers.getlist("content-length")
    if not lengths or len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdecimal() or len(lengths[0]) > 9:
        raise HTTPException(411, "A bounded Content-Length is required")
    length = int(lengths[0])
    if not 0 < length <= maximum or request.headers.get("transfer-encoding"):
        raise HTTPException(413, "Request exceeds size limits")
    if request.headers.get("content-type", "").split(";", 1)[0].lower() != "application/json":
        raise HTTPException(415, "Expected JSON")
    payload = bytearray()
    async for chunk in request.stream():
        if len(payload) + len(chunk) > length:
            raise HTTPException(413, "Request exceeds the declared length")
        payload.extend(chunk)
    try:
        if len(payload) != length:
            raise ValueError
        return json.loads(payload)
    except (ValueError, RecursionError) as exc:
        raise HTTPException(400, "Invalid request JSON") from exc


def mount_capture(app: FastAPI, axon: Axon, port: int = PORT) -> None:
    def origin(request: Request) -> None:
        if (request.headers.getlist("host") != [f"127.0.0.1:{port}"]
                or request.headers.getlist("origin") != [ORIGIN]):
            raise HTTPException(403, "Capture is scoped to the paired extension on loopback")

    @app.options("/capture")
    async def capture_preflight(request: Request):
        origin(request)
        headers = request.headers.get("access-control-request-headers", "").lower()
        if request.headers.get("access-control-request-method") != "POST" or not set(headers.replace(" ", "").split(",")) <= {"content-type", "x-hermes-pairing"}:
            raise HTTPException(403, "Unsupported capture request")
        return Response(status_code=204, headers={**HEADERS, "Access-Control-Allow-Methods": "POST",
                                                 "Access-Control-Allow-Headers": "Content-Type, X-Hermes-Pairing"})

    @app.post("/capture")
    async def capture(request: Request):
        from fastapi.responses import JSONResponse

        origin(request)
        token = request.headers.get("x-hermes-pairing", "")
        pairing = await run_in_threadpool(axon.store.private_setting, PAIRING)
        if (not pairing or len(token) != 43 or datetime.fromisoformat(pairing["expires"]) <= utcnow()
                or not hmac.compare_digest(pairing["digest"], sha256(token.encode()))):
            return JSONResponse({"detail": "Pair HERMES and the extension again"}, status_code=403, headers=HEADERS)
        try:
            capture_input = Capture.model_validate(await bounded_json(request, MAX_CAPTURE))
            result = await run_in_threadpool(axon.stage, SourceInput(kind=Kind.CAPTURE, **capture_input.model_dump()))
        except ValidationError as exc:
            raise HTTPException(422, "Invalid capture") from exc
        except ValueError as exc:
            raise HTTPException(422, "Capture requires a safe HTTPS page and selected links") from exc
        return JSONResponse({"status": "staged", "source": result["source"]["id"],
                             "opportunities": len(result["opportunities"])}, headers=HEADERS)
