"""
HiLo glasses manager — handles the Raspberry Pi WebSocket connection.
The Pi connects outbound to NEXUS; this manages that single persistent connection.
"""
import asyncio
import json
import logging
from datetime import datetime
from fastapi import WebSocket

logger = logging.getLogger(__name__)


class HiLoManager:
    def __init__(self):
        self._ws: WebSocket | None = None
        self._connected_at: datetime | None = None
        self._last_status: dict = {}
        self._pending_commands: asyncio.Queue = asyncio.Queue()

    @property
    def connected(self) -> bool:
        return self._ws is not None

    @property
    def status(self) -> dict:
        return {
            "connected": self.connected,
            "connected_at": self._connected_at.isoformat() if self._connected_at else None,
            **self._last_status,
        }

    async def connect(self, websocket: WebSocket, secret: str) -> bool:
        """Accept a new Pi connection after validating the secret."""
        import os
        expected = os.environ.get("NEXUS_SECRET", "nexus-dev-secret")
        if secret != expected:
            await websocket.close(code=4001)
            return False
        if self._ws is not None:
            await self._ws.close(code=4000)
        self._ws = websocket
        self._connected_at = datetime.utcnow()
        logger.info("HiLo glasses connected")
        return True

    def disconnect(self) -> None:
        self._ws = None
        self._connected_at = None
        logger.info("HiLo glasses disconnected")

    async def send_command(self, command: dict) -> bool:
        """Queue a command to send to the Pi."""
        if not self.connected:
            return False
        await self._pending_commands.put(command)
        return True

    async def speak(self, text: str) -> bool:
        return await self.send_command({"type": "speak", "text": text})

    async def display(self, text: str) -> bool:
        return await self.send_command({"type": "display", "text": text})

    async def capture(self) -> bool:
        """Ask the Pi to send a camera frame."""
        return await self.send_command({"type": "capture"})

    async def run(self, websocket: WebSocket) -> None:
        """Main loop: flush outgoing commands and receive incoming data."""
        async def _sender():
            while True:
                cmd = await self._pending_commands.get()
                try:
                    await websocket.send_text(json.dumps(cmd))
                except Exception:
                    break

        sender_task = asyncio.create_task(_sender())
        try:
            while True:
                raw = await websocket.receive_text()
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if msg.get("type") == "status":
                    self._last_status = {k: v for k, v in msg.items() if k != "type"}
                elif msg.get("type") == "frame":
                    # Store latest frame for dashboard
                    self._last_status["last_frame"] = msg.get("data")
                    self._last_status["last_frame_at"] = datetime.utcnow().isoformat()
        except Exception:
            pass
        finally:
            sender_task.cancel()
            self.disconnect()
