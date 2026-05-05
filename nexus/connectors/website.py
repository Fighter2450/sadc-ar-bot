"""
Website bot connector — calls the Flask admin server via HTTP.
"""
import logging
import os
import httpx

logger = logging.getLogger(__name__)

_BASE = os.environ.get("WEBSITE_BOT_URL", "http://localhost:5050")
_SECRET = os.environ.get("NEXUS_SECRET", "nexus-dev-secret")
_HEADERS = {"X-Nexus-Secret": _SECRET}


async def get_stats() -> dict:
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(f"{_BASE}/api/stats", headers=_HEADERS)
            return r.json()
    except Exception as e:
        logger.warning("Website bot stats failed: %s", e)
        return {"error": str(e)}


async def get_scheduler() -> dict:
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(f"{_BASE}/nexus/scheduler", headers=_HEADERS)
            return r.json()
    except Exception as e:
        logger.warning("Website bot scheduler failed: %s", e)
        return {"error": str(e)}


async def get_recent_sites(limit: int = 10) -> dict:
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(f"{_BASE}/nexus/recent-sites?limit={limit}", headers=_HEADERS)
            return r.json()
    except Exception as e:
        logger.warning("Website bot recent sites failed: %s", e)
        return {"error": str(e)}


async def toggle_scheduler(enabled: bool) -> dict:
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.post(
                f"{_BASE}/nexus/scheduler/toggle",
                json={"enabled": enabled},
                headers=_HEADERS,
            )
            return r.json()
    except Exception as e:
        logger.warning("Website bot toggle failed: %s", e)
        return {"error": str(e)}


async def trigger_run(city: str, category: str) -> dict:
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.post(
                f"{_BASE}/nexus/trigger",
                json={"city": city, "category": category},
                headers=_HEADERS,
            )
            return r.json()
    except Exception as e:
        logger.warning("Website bot trigger failed: %s", e)
        return {"error": str(e)}
