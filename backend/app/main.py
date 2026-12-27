"""FastAPI application: wiring, startup tasks and JSON error handling."""
import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import commentary, db, lagwatch, push, simulator, summary
from .ask import router as ask_router
from .auth import router as auth_router
from .auth import seed_users
from .chat import router as chat_router
from .config import settings
from .hub import hub
from .leaderboard import router as leaderboard_router
from .llm import llm
from .relay import Relay
from .matches import router as matches_router
from .predictions import router as predictions_router
from .push import router as push_router
from .security import SecurityHeaders
from .static import find_client_dir, mount_client
from .summary import router as summary_router

log = logging.getLogger("krikbuzz")
# Uvicorn only configures its own loggers, so without this the app's INFO lines (start-up
# configuration, for instance) are dropped and only warnings reach the log.
if not log.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(levelname)s:     %(name)s: %(message)s"))
    log.addHandler(_handler)
    log.setLevel(logging.INFO)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await db.open_pool()
    if llm.enabled:
        log.info("LLM configured: %s, model %s", llm.base_url, llm.model)
    else:
        log.info("LLM_API_KEY not set: template commentary, Ask the match unavailable")
    await db.migrate()
    await seed_users()
    await simulator.seed_matches()
    unsubscribe_ball = simulator.bus.subscribe(hub.on_ball, remote=True)
    unsubscribe_settled = simulator.bus.subscribe(hub.on_settled, topic="leaderboard", remote=True)
    unsubscribe_chat = simulator.bus.subscribe(hub.on_chat, topic="chat", remote=True)
    commentary.configure(settings.commentary_per_min, settings.llm_only_when_watched, hub.count)
    summary.configure(settings.llm_only_when_watched, hub.count)
    unsubscribe_commentary = simulator.bus.subscribe(commentary.on_ball)
    unsubscribe_lines = simulator.bus.subscribe(hub.on_commentary, topic="commentary", remote=True)
    unsubscribe_summary = simulator.bus.subscribe(summary.on_ball)
    unsubscribe_push = simulator.bus.subscribe(push.on_ball)
    if push.enabled:
        log.info("Wicket notifications on")
    unsubscribe_highlights = simulator.bus.subscribe(hub.on_summary, topic="summary", remote=True)

    relay = Relay(settings.redis_url, simulator.bus) if settings.redis_url else None
    if relay:
        await relay.start()

    stop = asyncio.Event()
    catch_up_task = asyncio.create_task(hub.run_catch_up(stop, settings.catch_up_s))
    sim_task = asyncio.create_task(simulator.run_auto_sim(stop)) if settings.auto_sim else None
    lag_task = asyncio.create_task(lagwatch.watch(stop))
    try:
        yield
    finally:
        unsubscribe_ball()
        unsubscribe_settled()
        unsubscribe_chat()
        unsubscribe_commentary()
        unsubscribe_lines()
        unsubscribe_summary()
        unsubscribe_push()
        unsubscribe_highlights()
        stop.set()
        if sim_task:
            await sim_task
        await catch_up_task
        await lag_task
        if relay:
            await relay.stop()
        await commentary.shutdown()
        await summary.shutdown()
        await push.shutdown()
        await llm.aclose()
        await db.close_pool()


app = FastAPI(title="Krikbuzz Live", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.add_middleware(SecurityHeaders)


@app.get("/api/health")
async def health():
    return {"status": "ok"}


app.include_router(auth_router)
app.include_router(matches_router)
app.include_router(predictions_router)
app.include_router(leaderboard_router)
app.include_router(chat_router)
app.include_router(ask_router)
app.include_router(summary_router)
app.include_router(push_router)


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await hub.serve(ws)


@app.exception_handler(StarletteHTTPException)
async def http_error(_request: Request, exc: StarletteHTTPException):
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None))


@app.exception_handler(RequestValidationError)
async def validation_error(_request: Request, exc: RequestValidationError):
    first = exc.errors()[0] if exc.errors() else {}
    where = ".".join(str(p) for p in first.get("loc", ()) if p != "body")
    message = f"Invalid request: {where} {first.get('msg', '')}".strip()
    return JSONResponse({"error": message}, status_code=400)


@app.exception_handler(Exception)
async def unhandled_error(_request: Request, exc: Exception):
    log.exception("unhandled error", exc_info=exc)
    return JSONResponse({"error": "Internal server error"}, status_code=500)


# Last, so it only answers what no API route claimed. Skipped when the client has not been built.
_client_dir = find_client_dir(settings.client_dir)
if _client_dir:
    mount_client(app, _client_dir)
else:
    log.info("client build not found; serving the API only")
