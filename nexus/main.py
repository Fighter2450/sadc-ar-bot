"""
NEXUS — central AI hub.
Serves the dashboard, handles chat via Claude, and manages the HiLo WebSocket.
"""
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent / ".env")

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import memory as mem
from .brain import Brain
from .connectors import trading, website
from .devices.hilo import HiLoManager

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s — %(message)s")
logger = logging.getLogger("nexus")

STATIC_DIR = Path(__file__).parent / "static"
NEXUS_SECRET = os.environ.get("NEXUS_SECRET", "nexus-dev-secret")

hilo = HiLoManager()
brain: Brain | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global brain
    await mem.init_db()
    brain = Brain(hilo)
    logger.info("NEXUS online")
    yield
    logger.info("NEXUS shutting down")


app = FastAPI(title="NEXUS", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


# ── Models ────────────────────────────────────────────────────────

class ChatRequest(BaseModel):
    message: str
    session_id: str = "default"


class ChatResponse(BaseModel):
    reply: str
    session_id: str


# ── Routes ───────────────────────────────────────────────────────

@app.get("/")
async def dashboard():
    return FileResponse(STATIC_DIR / "index.html")


@app.post("/api/chat", response_model=ChatResponse)
async def chat(req: ChatRequest):
    if brain is None:
        raise HTTPException(503, "NEXUS brain initializing")
    reply = await brain.chat(req.session_id, req.message)
    return ChatResponse(reply=reply, session_id=req.session_id)


@app.get("/api/status")
async def status():
    portfolio = await trading.get_portfolio()
    web_stats = await website.get_stats()
    web_sched = await website.get_scheduler()
    return {
        "nexus": "online",
        "trading": {
            "status": portfolio.get("status", "unknown"),
            "equity": portfolio.get("equity"),
            "unrealized_pl": portfolio.get("unrealized_pl"),
            "positions": len(portfolio.get("positions", [])),
        },
        "website": {
            "status": "online" if "error" not in web_stats else "offline",
            "total": web_stats.get("total", 0),
            "sent": web_stats.get("sent", 0),
            "deployed": web_stats.get("deployed", 0),
            "scheduler_running": web_sched.get("running", False),
            "current_city": web_sched.get("current_city"),
        },
        "hilo": hilo.status,
    }


@app.get("/api/hilo/status")
async def hilo_status():
    return hilo.status


# ── HiLo WebSocket ────────────────────────────────────────────────

@app.websocket("/ws/hilo")
async def hilo_ws(websocket: WebSocket, secret: str = ""):
    await websocket.accept()
    ok = await hilo.connect(websocket, secret)
    if not ok:
        return
    try:
        await hilo.run(websocket)
    except WebSocketDisconnect:
        hilo.disconnect()
