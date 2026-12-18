"""Loopback-only chat API and packaged Civic-Link web application."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, closing, suppress
from http.client import HTTPSConnection
import json
from pathlib import Path
import re
from threading import Event
from time import monotonic
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from .agent import SessionStore
from .web_access import TeamAccess
from .web_agent import Cancelled, SearchUnavailable, WebAgent
from .web_llm import (ModelError, RelayAuthError, RelayBlockedError, RelayBusyError, RelayConfigError,
                      RelayConnectionError, RelayFormatError, RelayQuotaError, RelayUnavailable)
from .web_retrieval import Retrieval


_LOOPBACK = re.compile(r"(?:127\.0\.0\.1|localhost|\[::1\])(?::\d{1,5})?")
_MAX_BYTES = 512 * 1024
_IDLE_SECONDS = 300
_ROAD_MAX_BYTES = 65536
_Point = tuple[
    Annotated[float, Field(strict=True, ge=124, le=132)],
    Annotated[float, Field(strict=True, ge=33, le=38.7)],
]


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8_000)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=2_000)
    history: list[Message] = Field(default_factory=list, max_length=12)
    topics: list[str] = Field(default_factory=list, max_length=12)
    sessionId: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{32}$")


class AccessRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: SecretStr = Field(min_length=1, max_length=160)
    remember: bool = Field(default=False, strict=True)


class ForgetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sessionId: str = Field(pattern=r"^[a-zA-Z0-9_-]{32}$")


class RoadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    consent: bool = Field(strict=True)
    origin: _Point
    offices: list[_Point] = Field(min_length=1, max_length=6)


def _road_routes(data, count):
    if not isinstance(data, dict) or data.get("code") != "Ok":
        raise ValueError
    matrix = data.get("distances")
    sources, destinations = data.get("sources"), data.get("destinations")
    if not all(isinstance(a, list) and len(a) == count for a in (matrix, sources, destinations)):
        raise ValueError
    if not all(isinstance(row, list) and len(row) == count for row in matrix):
        raise ValueError

    def near_road(waypoint):
        snap = waypoint.get("distance") if isinstance(waypoint, dict) else None
        return type(snap) in (int, float) and 0 <= snap <= 200

    def route(i):
        # The first row is the outward trip, the first column the return trip.
        out, back = matrix[0][i], matrix[i][0]
        if not all(near_road(a[j]) for a in (sources, destinations) for j in (0, i)):
            return None
        if not all(type(m) in (int, float) and 0 < m <= 1_000_000 for m in (out, back)):
            return None
        return {"outbound": out, "inbound": back}

    return [route(i) for i in range(1, count)]


def _road_lookup(body: RoadRequest):
    coords = [f"{body.origin[0]:.3f},{body.origin[1]:.3f}"]
    coords.extend(f"{lon:.5f},{lat:.5f}" for lon, lat in body.offices)
    path = "/table/v1/driving/" + ";".join(coords) + "?annotations=distance&generate_hints=false"
    # A single direct connection never follows redirects. The launcher sets SSL_CERT_FILE.
    with closing(HTTPSConnection("router.project-osrm.org", timeout=5)) as conn:
        conn.request("GET", path, headers={"User-Agent": "CivicLink/1.0", "Cache-Control": "no-store"})
        with closing(conn.getresponse()) as response:
            if response.status == 429:
                return None
            if response.status != 200:
                raise ValueError
            raw = response.read(_ROAD_MAX_BYTES + 1)
    if len(raw) > _ROAD_MAX_BYTES:
        raise ValueError
    return _road_routes(json.loads(raw), len(coords))


def _error(code, detail):
    return {"type": "error", "code": code, "detail": detail}


def create_app(web_dir: Path, db_path: Path, *, graph_dir: Path, state_dir: Path) -> FastAPI:
    relay = web_dir.parent / 'team-relay.txt'
    access = TeamAccess(relay.read_text(encoding='utf-8').strip() if relay.is_file() else None)
    sessions = SessionStore(state_dir / "paused.sqlite")
    retrieval = Retrieval(db_path, graph_dir)
    busy = asyncio.Lock()
    last_active = monotonic()
    next_road_lookup = 0.0

    async def expire():
        while True:
            await asyncio.sleep(30)
            async with busy:
                await asyncio.to_thread(sessions.purge_expired)
                if monotonic() - last_active >= _IDLE_SECONDS:
                    await asyncio.to_thread(retrieval.unload)

    @asynccontextmanager
    async def lifespan(app):
        cleanup = asyncio.create_task(expire())
        try:
            yield
        finally:
            cleanup.cancel()
            with suppress(asyncio.CancelledError):
                await cleanup

    app = FastAPI(openapi_url=None, lifespan=lifespan)

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        headers = request.headers
        host = headers.get("host", "").lower()
        origin = headers.get("origin")
        if not _LOOPBACK.fullmatch(host) or (
            origin is not None and origin != f"{request.scope['scheme']}://{host}"
        ):
            return JSONResponse({"detail": "이 기기의 웹 화면에서만 이용할 수 있습니다."}, 403)
        if headers.get("sec-fetch-site") not in (None, "same-origin", "none"):
            return JSONResponse({"detail": "앱에서 직접 열어 주세요."}, 403)
        if request.method == "POST":
            if headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
                return JSONResponse({"detail": "JSON 형식으로 요청해 주세요."}, 415)
            # Browser JSON requests have a known length. Avoid unbounded body buffering.
            size = headers.get("content-length", "")
            if not re.fullmatch(r"[0-9]{1,6}", size) or int(size) > _MAX_BYTES:
                return JSONResponse({"detail": "요청이 너무 깁니다. 대화를 줄여 주세요."}, 413)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
            "font-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
        )
        response.headers["Referrer-Policy"] = "no-referrer"
        # The launcher can serve a newer build on the same loopback port.
        # Refresh the entry point while keeping content-hashed assets cacheable.
        if request.url.path in ("/", "/index.html") or request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError):
        # FastAPI's default validation response can echo the full submitted key.
        detail = "입력한 내용을 확인해 주세요." if request.url.path != "/api/chat" else "질문은 1~2,000자로 적어 주세요."
        return JSONResponse({"detail": detail}, 422)

    @app.get("/api/status")
    def status():
        return access.status()

    @app.post("/api/road-distance")
    async def road_distance(body: RoadRequest):
        nonlocal next_road_lookup
        if not body.consent:
            raise HTTPException(422, "도로 거리 조회에 동의해 주세요.")
        # Reserve the app-wide slot before yielding to any other browser tab.
        now = monotonic()
        if now < next_road_lookup:
            raise HTTPException(429, "잠시 후 다시 시도해 주세요.", headers={"Retry-After": "1"})
        next_road_lookup = now + 1
        try:
            routes = await asyncio.wait_for(asyncio.to_thread(_road_lookup, body), timeout=8)
        except Exception:
            # Transport and decoding errors may contain the location-bearing request path.
            raise HTTPException(503, "도로 거리를 확인할 수 없어요.") from None
        if routes is None:
            raise HTTPException(429, "잠시 후 다시 시도해 주세요.")
        return {"routes": routes}

    @app.post("/api/access")
    def activate(body: AccessRequest):
        try:
            access.activate(body.code.get_secret_value().strip(), body.remember)
        except (RelayAuthError, RelayConfigError) as exc:
            raise HTTPException(400, str(exc)) from None
        return access.status()

    @app.post("/api/access/forget")
    def clear():
        try:
            access.clear()
        except RelayConfigError as exc:
            raise HTTPException(400, str(exc)) from None
        return access.status()

    @app.post("/api/forget")
    def forget(body: ForgetRequest):
        sessions.finish(body.sessionId)
        return {"ok": True}

    def run(body, emit, interrupted, preview):
        try:
            client = access.client()
            if not client.available():
                return _error("access", "팀에서 받은 이용 코드를 입력하면 대화를 시작할 수 있어요.")
            emit("prepare")
            history = [m.model_dump() for m in body.history]
            agent = WebAgent(retrieval, client, sessions, history, emit, interrupted,
                             topics=body.topics, preview=preview)
            return {"type": "result", **agent.chat(body.question, body.sessionId)}
        except Cancelled:
            return _error("cancelled", "요청을 멈췄어요.")
        except (RelayConfigError, RelayAuthError) as exc:
            return _error("access", str(exc))
        except RelayQuotaError as exc:
            return _error("quota", str(exc))
        except RelayUnavailable as exc:
            return _error("unavailable", str(exc))
        except RelayBusyError:
            return _error("busy", "지금은 요청이 많아요. 잠시 후 다시 보내 주세요.")
        except RelayBlockedError:
            return _error("blocked", "이 답변은 표시할 수 없어요. 개인정보를 빼고 필요한 민원을 적어 주세요.")
        except RelayConnectionError:
            return _error("connection", "답변 서비스에 연결하지 못했어요. 잠시 후 다시 보내 주세요.")
        except RelayFormatError:
            return _error("format", "답변 형식을 확인하지 못했어요. 질문을 그대로 다시 보낼 수 있어요.")
        except ModelError:
            return _error("reply", "답변을 완성하지 못했어요. 필요한 서류나 신청 방법을 조금 더 구체적으로 적어 주세요.")
        except (SearchUnavailable, ValueError, OSError, ImportError, RuntimeError):
            return _error("search", "민원 자료를 불러오지 못했어요. 설치 파일을 확인해 주세요.")
        except Exception:
            # Avoid logging request payloads or the upstream failure, even on an unexpected error.
            return _error("internal", "대화를 이어가지 못했어요. 잠시 후 다시 보내 주세요.")

    @app.post("/api/chat")
    async def chat(body: ChatRequest, request: Request):
        streamed = "application/x-ndjson" in request.headers.get("accept", "")
        events = asyncio.Queue()
        interrupted = Event()
        loop = asyncio.get_running_loop()

        def enqueue(packet):
            if not interrupted.is_set():
                loop.call_soon_threadsafe(events.put_nowait, packet)

        def emit(stage):
            enqueue({"type": "progress", "stage": stage})

        def preview(delta):
            enqueue({"type": "reset"} if delta is None else {"type": "delta", "text": delta})

        async def worker():
            nonlocal last_active
            if busy.locked():
                emit("queued")
            async with busy:
                if interrupted.is_set():
                    return
                result = await asyncio.to_thread(run, body, emit, interrupted, preview if streamed else None)
                last_active = monotonic()
                await events.put(result)

        async def packets():
            task = asyncio.create_task(worker())
            try:
                while True:
                    row = await events.get()
                    yield row
                    if row["type"] in ("result", "error"):
                        return
            finally:
                interrupted.set()
                # A worker inside native inference must retain the lock until it has stopped.
                if not task.done():
                    app.state.jobs.add(task)
                    task.add_done_callback(app.state.jobs.discard)

        if streamed:
            async def lines():
                async for packet in packets():
                    yield json.dumps(packet, ensure_ascii=False, separators=(",", ":")) + "\n"
            return StreamingResponse(lines(), media_type="application/x-ndjson")

        async for packet in packets():
            if packet["type"] == "result":
                return packet
            if packet["type"] == "error":
                code = {"access": 401, "quota": 429, "reply": 502, "format": 502, "blocked": 502}.get(packet["code"], 503)
                return JSONResponse(packet, code)

    app.state.jobs = set()
    app.mount("/", StaticFiles(directory=web_dir, html=True), name="web")
    return app
