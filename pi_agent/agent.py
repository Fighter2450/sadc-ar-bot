#!/usr/bin/env python3
"""
HiLo Pi Agent — connects the Raspberry Pi to NEXUS.
Runs on the Pi inside the HiLo glasses.

Usage:
    python agent.py

Set environment variables in a .env file:
    NEXUS_URL=wss://your-nexus.railway.app/ws/hilo
    NEXUS_SECRET=your-secret
"""
import asyncio
import base64
import json
import logging
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import websockets
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("hilo-agent")

NEXUS_URL    = os.environ.get("NEXUS_URL", "ws://localhost:8000/ws/hilo")
NEXUS_SECRET = os.environ.get("NEXUS_SECRET", "nexus-dev-secret")
RECONNECT_DELAY = 5  # seconds between reconnect attempts

# Optional: camera support (requires picamera2 or opencv)
try:
    import cv2
    CAM_AVAILABLE = True
except ImportError:
    CAM_AVAILABLE = False

# Optional: text-to-speech
def _speak(text: str) -> None:
    try:
        subprocess.run(["espeak", "-s", "160", text], timeout=10, check=False)
    except FileNotFoundError:
        try:
            subprocess.run(["espeak-ng", text], timeout=10, check=False)
        except FileNotFoundError:
            logger.warning("TTS not available (install espeak): %s", text)


def _get_battery() -> int | None:
    """Read battery percentage from Pi UPS HAT or system."""
    try:
        path = Path("/sys/class/power_supply/BAT0/capacity")
        if path.exists():
            return int(path.read_text().strip())
    except Exception:
        pass
    return None


def _capture_frame() -> str | None:
    """Capture a JPEG frame from the camera, return as base64."""
    if not CAM_AVAILABLE:
        return None
    try:
        cap = cv2.VideoCapture(0)
        ok, frame = cap.read()
        cap.release()
        if not ok:
            return None
        _, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 60])
        return base64.b64encode(buf.tobytes()).decode()
    except Exception as e:
        logger.warning("Camera capture failed: %s", e)
        return None


async def run_agent():
    url = f"{NEXUS_URL}?secret={NEXUS_SECRET}"
    logger.info("Connecting to NEXUS at %s", NEXUS_URL)

    async with websockets.connect(url, ping_interval=30, ping_timeout=10) as ws:
        logger.info("Connected to NEXUS")

        # Send initial status
        battery = _get_battery()
        await ws.send(json.dumps({
            "type": "status",
            "device": "hilo",
            "battery": battery,
            "camera": CAM_AVAILABLE,
            "tts": True,
            "connected_at": datetime.utcnow().isoformat(),
        }))

        async def heartbeat():
            while True:
                await asyncio.sleep(30)
                try:
                    await ws.send(json.dumps({
                        "type": "status",
                        "battery": _get_battery(),
                        "ts": datetime.utcnow().isoformat(),
                    }))
                except Exception:
                    break

        asyncio.create_task(heartbeat())

        async for raw in ws:
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue

            cmd_type = msg.get("type")
            logger.info("Command received: %s", cmd_type)

            if cmd_type == "speak":
                text = msg.get("text", "")
                logger.info("Speaking: %s", text)
                asyncio.get_event_loop().run_in_executor(None, _speak, text)

            elif cmd_type == "display":
                # Future: send to display overlay (e.g. PyGame, framebuffer)
                logger.info("Display: %s", msg.get("text", ""))

            elif cmd_type == "capture":
                frame = _capture_frame()
                if frame:
                    await ws.send(json.dumps({"type": "frame", "data": frame}))
                else:
                    await ws.send(json.dumps({"type": "frame", "data": None, "error": "No camera"}))

            elif cmd_type == "ping":
                await ws.send(json.dumps({"type": "pong"}))


async def main():
    while True:
        try:
            await run_agent()
        except websockets.exceptions.ConnectionClosed as e:
            logger.warning("Connection closed (%s), reconnecting in %ds...", e, RECONNECT_DELAY)
        except OSError as e:
            logger.warning("Connection failed (%s), retrying in %ds...", e, RECONNECT_DELAY)
        except Exception as e:
            logger.exception("Unexpected error: %s", e)
        await asyncio.sleep(RECONNECT_DELAY)


if __name__ == "__main__":
    asyncio.run(main())
