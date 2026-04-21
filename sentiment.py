"""
Sentiment Scanner
=================
Checks Reddit + Yahoo Finance news headlines before opening a new position.
Returns a compound score from -1.0 (very bearish) to +1.0 (very bullish).

Sources:
  - Reddit JSON API (no auth needed) — r/wallstreetbets, r/stocks, r/options
  - Yahoo Finance RSS headlines
  - Finviz news RSS

Scoring (VADER):
  > +0.10  → BULLISH  — safe to open
  -0.10 to +0.10 → NEUTRAL  — safe to open
  < -0.10  → BEARISH  — skip new position
  < -0.25  → VERY BEARISH — definitely skip

No API keys required. All public endpoints.
"""

import logging
import time
import requests
from datetime import datetime, timezone

log = logging.getLogger("sentiment")

HEADERS = {
    "User-Agent": "Mozilla/5.0 TradingResearch/1.0"
}

REDDIT_SUBS  = ["wallstreetbets", "stocks", "options", "investing"]
YAHOO_RSS    = "https://finance.yahoo.com/rss/headline?s={symbol}"
FINVIZ_RSS   = "https://finviz.com/rss.ashx?t={symbol}"

# Cache results for 30 minutes to avoid hammering APIs during 15-min checks
_cache: dict = {}
CACHE_TTL = 30 * 60  # seconds


def _reddit_titles(symbol: str, limit: int = 20) -> list:
    """Fetch recent Reddit post titles mentioning the symbol (past 24h)."""
    texts = []
    for sub in REDDIT_SUBS:
        try:
            url = f"https://www.reddit.com/r/{sub}/search.json"
            params = {
                "q": symbol,
                "sort": "hot",
                "limit": limit,
                "restrict_sr": 1,
                "t": "day",
            }
            r = requests.get(url, headers=HEADERS, params=params, timeout=8)
            if r.status_code == 200:
                children = r.json().get("data", {}).get("children", [])
                for post in children:
                    title = post.get("data", {}).get("title", "")
                    if title and symbol.upper() in title.upper():
                        texts.append(title)
            time.sleep(0.3)  # be polite to Reddit
        except Exception as e:
            log.debug("Reddit r/%s/%s: %s", sub, symbol, e)
    return texts


def _yahoo_headlines(symbol: str) -> list:
    """Fetch Yahoo Finance RSS news headlines for the symbol."""
    texts = []
    try:
        from bs4 import BeautifulSoup
        url = YAHOO_RSS.format(symbol=symbol)
        r = requests.get(url, headers=HEADERS, timeout=8)
        if r.status_code == 200:
            soup = BeautifulSoup(r.text, "xml")
            for item in soup.find_all("item")[:15]:
                t = item.find("title")
                if t:
                    texts.append(t.get_text())
    except Exception as e:
        log.debug("Yahoo RSS %s: %s", symbol, e)
    return texts


def _finviz_headlines(symbol: str) -> list:
    """Fetch Finviz news RSS headlines for the symbol."""
    texts = []
    try:
        from bs4 import BeautifulSoup
        url = FINVIZ_RSS.format(symbol=symbol)
        r = requests.get(url, headers=HEADERS, timeout=8)
        if r.status_code == 200:
            soup = BeautifulSoup(r.text, "xml")
            for item in soup.find_all("item")[:10]:
                t = item.find("title")
                if t:
                    texts.append(t.get_text())
    except Exception as e:
        log.debug("Finviz RSS %s: %s", symbol, e)
    return texts


def _vader_score(text: str) -> float:
    """Score a single text using VADER sentiment (social-media optimized)."""
    try:
        from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
        analyzer = SentimentIntensityAnalyzer()
        return analyzer.polarity_scores(text)["compound"]
    except ImportError:
        # Fallback: simple keyword counting if vaderSentiment not installed
        text_lower = text.lower()
        bullish_words = ["surge", "rally", "bullish", "breakout", "buy", "growth",
                         "beat", "record", "profit", "gain", "up", "rise", "strong"]
        bearish_words = ["crash", "drop", "bearish", "dump", "sell", "loss", "miss",
                         "down", "fall", "weak", "concern", "risk", "fear", "decline"]
        bull = sum(1 for w in bullish_words if w in text_lower)
        bear = sum(1 for w in bearish_words if w in text_lower)
        total = bull + bear
        if total == 0:
            return 0.0
        return (bull - bear) / total


def get_sentiment(symbol: str) -> float:
    """
    Returns compound sentiment score for a stock symbol.
      +1.0 = extremely bullish
       0.0 = neutral
      -1.0 = extremely bearish

    Results are cached for 30 minutes to avoid redundant API calls.
    """
    now = time.time()

    # Return cached result if fresh
    if symbol in _cache:
        cached_score, cached_time = _cache[symbol]
        if now - cached_time < CACHE_TTL:
            log.info("%s: Sentiment (cached) score=%.3f", symbol, cached_score)
            return cached_score

    # Gather all sources
    texts = []
    texts.extend(_reddit_titles(symbol))
    texts.extend(_yahoo_headlines(symbol))
    texts.extend(_finviz_headlines(symbol))

    if not texts:
        log.info("%s: No sentiment data found — defaulting to neutral (0.0)", symbol)
        _cache[symbol] = (0.0, now)
        return 0.0

    scores = [_vader_score(t) for t in texts]
    avg = round(sum(scores) / len(scores), 4)

    _cache[symbol] = (avg, now)
    log.info("%s: Sentiment score=%.3f [%s] from %d headlines",
             symbol, avg, sentiment_label(avg), len(texts))
    return avg


def sentiment_label(score: float) -> str:
    if score > 0.25:
        return "VERY BULLISH"
    elif score > 0.10:
        return "BULLISH"
    elif score < -0.25:
        return "VERY BEARISH"
    elif score < -0.10:
        return "BEARISH"
    return "NEUTRAL"


def sentiment_ok(symbol: str, threshold: float = -0.15) -> tuple:
    """
    Returns (ok: bool, score: float, label: str).
    ok=True means sentiment is acceptable to open a new position.
    Blocks if score < threshold (default -0.15).
    """
    score = get_sentiment(symbol)
    label = sentiment_label(score)
    ok = score >= threshold
    return ok, score, label


if __name__ == "__main__":
    import sys
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    symbols = sys.argv[1:] if len(sys.argv) > 1 else ["NVDA", "PLTR", "COIN", "MSTR"]
    print("\n=== Sentiment Scan ===")
    for sym in symbols:
        ok, score, label = sentiment_ok(sym)
        status = "✅ OPEN" if ok else "❌ SKIP"
        print(f"  {sym:<6}  {score:+.3f}  {label:<14}  {status}")
    print()
