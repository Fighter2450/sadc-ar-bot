"""
NEXUS brain — Claude claude-sonnet-4-6 with tool use.
Dispatches to trading bot, website bot, and HiLo glasses.
"""
import json
import logging
import os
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
After executing a command, confirm what was done and what the current state is."""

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
]


class Brain:
    def __init__(self, hilo: HiLoManager):
        self.client = anthropic.AsyncAnthropic(api_key=os.environ.get("ANTHROPIC_API_KEY"))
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

        # Agentic loop — Claude may call multiple tools before responding
        while True:
            response = await self.client.messages.create(
                model="claude-sonnet-4-6",
                max_tokens=2048,
                system=SYSTEM_PROMPT,
                tools=TOOLS,
                messages=messages,
            )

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
