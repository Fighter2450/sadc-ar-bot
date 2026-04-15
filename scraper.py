"""
Capitol Trades scraper.
Fetches recent trades for a given politician by parsing the Next.js
server-component JSON embedded in the page HTML.
"""

import json
import logging
import re
import time

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

BASE_URL = "https://www.capitoltrades.com"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.capitoltrades.com/",
}

# Capitol Trades reports values as range midpoints / maximums.
# Map raw value to a human-readable label.
VALUE_RANGE_LABELS = {
    1_000: "$1K–$15K",
    15_000: "$15K–$50K",
    50_000: "$50K–$100K",
    100_000: "$100K–$250K",
    250_000: "$250K–$500K",
    500_000: "$500K–$1M",
    1_000_000: "$1M+",
}


def _value_to_label(value: int) -> str:
    for threshold, label in sorted(VALUE_RANGE_LABELS.items()):
        if value <= threshold:
            return label
    return "$1M+"


def _extract_json_chunks(html: str) -> list:
    """
    Next.js embeds RSC payload in <script> tags as:
      self.__next_f.push([1, "...escaped JSON..."])
    We collect every string chunk and reassemble them.
    """
    chunks = []
    pattern = re.compile(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)', re.DOTALL)
    for match in pattern.finditer(html):
        raw = match.group(1)
        # Unescape the JS string
        try:
            chunk = raw.encode("utf-8").decode("unicode_escape")
        except Exception:
            chunk = raw
        chunks.append(chunk)
    return chunks


def _find_trades_in_chunk(chunk: str) -> list[dict]:
    """
    Search a JSON chunk string for the trades array.
    The data structure looks like: {"data": [...trades...], "meta": {...}}
    """
    trades = []
    # Find all JSON objects that look like trades (have txType and issuer)
    # Try to parse any embedded JSON objects
    idx = 0
    while idx < len(chunk):
        start = chunk.find('{"_txId":', idx)
        if start == -1:
            break
        # Find the matching closing brace
        depth = 0
        end = start
        for i in range(start, min(start + 5000, len(chunk))):
            if chunk[i] == "{":
                depth += 1
            elif chunk[i] == "}":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
        try:
            obj = json.loads(chunk[start:end])
            if "txType" in obj and "issuer" in obj:
                trades.append(obj)
        except json.JSONDecodeError:
            pass
        idx = start + 1
    return trades


def _parse_trade(raw: dict) -> dict | None:
    """
    Normalise a raw Capitol Trades object into a clean trade dict.
    Returns None if the trade isn't a copyable US stock trade.
    """
    issuer = raw.get("issuer") or {}
    ticker_raw = issuer.get("issuerTicker", "")

    # Only US-listed tickers (format "MSFT:US")
    if not ticker_raw or not ticker_raw.endswith(":US"):
        return None

    ticker = ticker_raw.replace(":US", "").strip().upper()

    # Skip multi-word / structured product tickers
    if not re.match(r"^[A-Z]{1,5}$", ticker):
        return None

    tx_type = raw.get("txType", "").lower()
    if tx_type not in ("buy", "sell"):
        return None

    return {
        "tx_id": raw.get("_txId"),
        "politician_id": raw.get("_politicianId"),
        "politician_name": (
            f"{raw.get('politician', {}).get('firstName', '')} "
            f"{raw.get('politician', {}).get('lastName', '')}"
        ).strip(),
        "ticker": ticker,
        "tx_type": tx_type,
        "tx_date": raw.get("txDate"),
        "pub_date": raw.get("pubDate"),
        "value": raw.get("value", 0),
        "value_label": _value_to_label(raw.get("value", 0)),
        "issuer_name": issuer.get("issuerName", ""),
        "sector": issuer.get("sector", ""),
    }


def fetch_trades(politician_id: str, lookback_days: int = 90, retries: int = 3) -> list[dict]:
    """
    Fetch and parse recent trades for a politician from Capitol Trades.

    Args:
        politician_id: Capitol Trades politician ID (e.g. "G000583")
        lookback_days: How far back to look (30, 90, 180, or 365)
        retries: Number of HTTP retries on failure

    Returns:
        List of normalised trade dicts, newest first.
    """
    url = (
        f"{BASE_URL}/trades"
        f"?politician={politician_id}"
        f"&txDate={lookback_days}d"
        f"&txType=buy,sell"
        f"&pageSize=50"
    )

    html = None
    for attempt in range(retries):
        try:
            resp = requests.get(url, headers=HEADERS, timeout=30)
            resp.raise_for_status()
            html = resp.text
            break
        except requests.RequestException as exc:
            logger.warning("Attempt %d/%d failed: %s", attempt + 1, retries, exc)
            if attempt < retries - 1:
                time.sleep(5 * (attempt + 1))

    if html is None:
        logger.error("Failed to fetch Capitol Trades page after %d retries", retries)
        return []

    # Strategy 1: parse __next_f RSC chunks
    trades = []
    for chunk in _extract_json_chunks(html):
        found = _find_trades_in_chunk(chunk)
        trades.extend(found)

    # Strategy 2: fallback — look for JSON blobs anywhere in the page
    if not trades:
        logger.debug("RSC chunks empty, falling back to full-page scan")
        trades = _find_trades_in_chunk(html)

    # Strategy 3: try BFF API directly
    if not trades:
        logger.debug("Page scan empty, trying BFF API")
        trades = _fetch_from_bff(politician_id, lookback_days)

    parsed = []
    seen_ids = set()
    for raw in trades:
        trade = _parse_trade(raw)
        if trade and trade["tx_id"] not in seen_ids:
            seen_ids.add(trade["tx_id"])
            parsed.append(trade)

    # Sort newest publication date first
    parsed.sort(key=lambda t: t.get("pub_date") or "", reverse=True)
    logger.info("Fetched %d copyable trades for politician %s", len(parsed), politician_id)
    return parsed


def _fetch_from_bff(politician_id: str, lookback_days: int) -> list[dict]:
    """
    Attempt to fetch from the undocumented BFF API.
    """
    bff_url = (
        f"https://bff.capitoltrades.com/trades"
        f"?politician={politician_id}"
        f"&txDate={lookback_days}d"
        f"&txType=buy,sell"
        f"&pageSize=50"
    )
    bff_headers = {
        **HEADERS,
        "Origin": "https://www.capitoltrades.com",
        "Referer": "https://www.capitoltrades.com/",
        "sec-fetch-site": "same-site",
    }
    try:
        resp = requests.get(bff_url, headers=bff_headers, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        return data.get("data", [])
    except Exception as exc:
        logger.warning("BFF API failed: %s", exc)
        return []
