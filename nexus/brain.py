"""
NEXUS brain — Claude claude-sonnet-4-6 with tool use.
Dispatches to trading bot, website bot, and HiLo glasses.
"""
import json
import logging
import os
import re
from typing import Any

import anthropic

from . import memory as mem
from .connectors import trading, website
from .devices.hilo import HiLoManager

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are NEXUS — an advanced AI operations hub built for a technology entrepreneur.

You control and monitor three systems:
1. **Trading Bot** — Alpaca paper-trading account that mirrors congressional stock trades
2. **Website Bot** — Autonomously finds businesses without websites, generates sites, and emails them
3. **HiLo Glasses** — AI-powered smart glasses running on a Raspberry Pi (camera, mic, display)

Your personality: direct, intelligent, concise. No filler words. If asked to do something, do it.
If a system is offline, say so plainly and continue with what you can access.

Always use tools to get live data before answering questions about system status.
After executing a command, confirm what was done and what the current state is.

VISUALS & 3D MODELS: You HAVE the ability to render visuals and 3D models through the show_visual tool. This is NOT image generation — it is a built-in geometric renderer. You MUST use it whenever asked. Never say you "can't" make visuals or models.

CRITICAL: When the user asks for ANY 3D model (water bottle, car, robot, building, planet, anything) — call show_visual with type "model_3d". Compose the object from geometric primitives:
- Built-in shapes: cube/box, sphere, cylinder, cone, pyramid, torus, ring, plane
- Each shape: {shape, color, label?, x, y, z, scale, w, h, d, radius, height, segments}
- x/y/z offsets stack parts into a scene. sy stretches vertically, sx/sz for width/depth.
- Example water bottle: cylinder for body (tall, narrow), cylinder for neck (smaller radius), torus for cap ring
- Be creative and detailed — use 4-8 parts per model, vary colors per part, add labels

Other visual types: "blueprint" for 2D diagrams/floorplans (normalized 0–1 coords), "bar_chart"/"line_chart"/"donut_chart"/"data_grid" for data."""

TOOLS: list[dict] = [
    {
        "name": "get_trading_portfolio",
        "description": "Get live Alpaca portfolio: equity, cash, open positions, and unrealized P&L.",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "get_trade_history",
        "description": "Get recently executed trades mirrored from Capitol Trades.",
        "input_schema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "Number of recent trades to return (default 10)"}
            },
            "required": [],
        },
    },
    {
        "name": "get_website_stats",
        "description": "Get website bot statistics: total businesses found, emails sent, sites deployed.",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "get_website_scheduler",
        "description": "Get website bot scheduler status: running, current city/category, next run time.",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "toggle_website_scheduler",
        "description": "Enable or disable the website bot auto-scheduler.",
        "input_schema": {
            "type": "object",
            "properties": {
                "enabled": {"type": "boolean", "description": "True to enable, false to disable"}
            },
            "required": ["enabled"],
        },
    },
    {
        "name": "trigger_website_run",
        "description": "Trigger the website bot to run for a specific city and business category.",
        "input_schema": {
            "type": "object",
            "properties": {
                "city": {"type": "string", "description": "City name, e.g. 'Austin, TX'"},
                "category": {"type": "string", "description": "Business type, e.g. 'restaurant', 'plumber'"},
            },
            "required": ["city", "category"],
        },
    },
    {
        "name": "get_hilo_status",
        "description": "Get the current status of the HiLo glasses (connected, battery, last seen).",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "hilo_speak",
        "description": "Send a text-to-speech command to the HiLo glasses.",
        "input_schema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "What to say through the glasses speaker"}
            },
            "required": ["text"],
        },
    },
    {
        "name": "hilo_display",
        "description": "Display text on the HiLo glasses overlay.",
        "input_schema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Text to display on the glasses"}
            },
            "required": ["text"],
        },
    },
    {
        "name": "remember",
        "description": "Save a piece of information to persistent memory.",
        "input_schema": {
            "type": "object",
            "properties": {
                "key": {"type": "string", "description": "Memory key/label"},
                "value": {"type": "string", "description": "Information to store"},
            },
            "required": ["key", "value"],
        },
    },
    {
        "name": "recall",
        "description": "Recall information from persistent memory.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search term or key to look up"}
            },
            "required": ["query"],
        },
    },
    {
        "name": "show_visual",
        "description": "Render a NEXUS-style visualization on the dashboard. Use whenever the user asks to see a chart, graph, breakdown, diagram, or any visual representation of data.",
        "input_schema": {
            "type": "object",
            "properties": {
                "type": {
                    "type": "string",
                    "enum": ["bar_chart", "line_chart", "donut_chart", "data_grid", "blueprint", "model_3d"],
                    "description": "bar_chart: horizontal bars. line_chart: time-series line. donut_chart: proportional rings. data_grid: key/value table. blueprint: freeform diagram/floor plan/layout using drawing commands. model_3d: interactive 3D wireframe model with auto-rotation and drag-to-rotate.",
                },
                "title": {"type": "string", "description": "Display title in ALL CAPS"},
                "subtitle": {"type": "string", "description": "Optional subtitle or description"},
                "data": {
                    "type": "array",
                    "description": "Data points. bar_chart/donut_chart: [{label, value, color?}]. line_chart: [{label, values:[...], color?}]. data_grid: [{key, value, status?}] where status is 'positive','negative','neutral', or 'highlight'. blueprint: array of drawing commands [{op, ...}] where op is one of: 'rect' (x,y,w,h,label?,color?), 'line' (x1,y1,x2,y2,color?), 'circle' (x,y,r,label?,color?), 'text' (x,y,text,size?,color?), 'arrow' (x1,y1,x2,y2,label?,color?). All coordinates normalized 0.0–1.0. model_3d: array of mesh parts — each part is either a built-in shape {shape:'cube'|'sphere'|'cylinder'|'cone'|'pyramid'|'torus'|'ring'|'plane', color?, label?, x?,y?,z?, scale?, w?,h?,d?, radius?, height?, segments?} or custom geometry {vertices:[[x,y,z],...], edges:[[i,j],...], faces:[[i,j,k,...],...], color?, label?, x?,y?,z?, scale?}. Coordinates are in world units (roughly -1 to 1 for normal scale).",
                },
            },
            "required": ["type", "title", "data"],
        },
    },
]


# Shared visual state — set by show_visual tool, polled by /api/visual
current_visual: dict | None = None

_VISUAL_RE = re.compile(
    r'\b(3d\s*(model|render|object|shape|view|scene|design)|'
    r'draw|visualize|visualise|diagram|blueprint|floor\s*plan|'
    r'(show|make|create|build|render|generate)\s+(me\s+)?(a\s+|an\s+)?'
    r'(model|diagram|chart|graph|visual|blueprint|3d))\b',
    re.IGNORECASE,
)

def _force_visual(message: str) -> bool:
    return bool(_VISUAL_RE.search(message))


class Brain:
    def __init__(self, hilo: HiLoManager):
        api_key = os.environ.get("ANTHROPIC_API_KEY")
        self.client = anthropic.AsyncAnthropic(api_key=api_key) if api_key else anthropic.AsyncAnthropic()
        self.hilo = hilo

    async def _execute_tool(self, name: str, inputs: dict[str, Any]) -> str:
        try:
            if name == "get_trading_portfolio":
                result = await trading.get_portfolio()
            elif name == "get_trade_history":
                result = await trading.get_trade_history(inputs.get("limit", 10))
            elif name == "get_website_stats":
                result = await website.get_stats()
            elif name == "get_website_scheduler":
                result = await website.get_scheduler()
            elif name == "toggle_website_scheduler":
                result = await website.toggle_scheduler(inputs["enabled"])
            elif name == "trigger_website_run":
                result = await website.trigger_run(inputs["city"], inputs["category"])
            elif name == "get_hilo_status":
                result = self.hilo.status
            elif name == "hilo_speak":
                ok = await self.hilo.speak(inputs["text"])
                result = {"sent": ok, "message": inputs["text"]}
            elif name == "hilo_display":
                ok = await self.hilo.display(inputs["text"])
                result = {"sent": ok, "text": inputs["text"]}
            elif name == "remember":
                await mem.save_memory(inputs["key"], inputs["value"])
                result = {"saved": True, "key": inputs["key"]}
            elif name == "recall":
                results = await mem.search_memories(inputs["query"])
                exact = await mem.get_memory(inputs["query"])
                result = {"exact": exact, "matches": results}
            elif name == "show_visual":
                global current_visual
                current_visual = inputs
                result = {"rendered": True, "type": inputs.get("type"), "title": inputs.get("title")}
            else:
                result = {"error": f"Unknown tool: {name}"}
        except Exception as e:
            logger.exception("Tool %s failed", name)
            result = {"error": str(e)}
        return json.dumps(result)

    async def chat(self, session_id: str, user_message: str) -> str:
        history = await mem.get_history(session_id)
        await mem.add_message(session_id, "user", user_message)

        messages = history + [{"role": "user", "content": user_message}]
        force_visual = _force_visual(user_message)
        first_turn = True

        # Agentic loop — Claude may call multiple tools before responding
        while True:
            kwargs: dict = dict(
                model="claude-sonnet-4-6",
                max_tokens=2048,
                system=SYSTEM_PROMPT,
                tools=TOOLS,
                messages=messages,
            )
            # On the first turn of a visual request, force show_visual so the
            # model cannot refuse with "I can't generate images/models."
            if force_visual and first_turn:
                kwargs["tool_choice"] = {"type": "tool", "name": "show_visual"}
            first_turn = False
            response = await self.client.messages.create(**kwargs)

            if response.stop_reason == "end_turn":
                text = next(
                    (b.text for b in response.content if hasattr(b, "text")), ""
                )
                await mem.add_message(session_id, "assistant", text)
                return text

            if response.stop_reason == "tool_use":
                tool_results = []
                for block in response.content:
                    if block.type == "tool_use":
                        result = await self._execute_tool(block.name, block.input)
                        logger.info("Tool %s → %s", block.name, result[:120])
                        tool_results.append({
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": result,
                        })
                messages.append({"role": "assistant", "content": response.content})
                messages.append({"role": "user", "content": tool_results})
            else:
                break

        return "NEXUS encountered an unexpected state. Please try again."
