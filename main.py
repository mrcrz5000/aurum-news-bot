"""
GOLD ANALYSIS BOT V3.2
Educational market-structure analysis only.
No trade execution, BUY/SELL instructions, SL/TP, or position sizing.

Install:
    pip install "python-telegram-bot>=20,<22" yfinance pandas numpy

Environment:
    BOT_TOKEN=your_telegram_bot_token
"""

import asyncio
import logging
import os
import re
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from html import unescape

import numpy as np
import pandas as pd
import yfinance as yf

from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes

# =========================================================
# SETTINGS
# =========================================================

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("goldbot")

SYMBOLS = ["XAUUSD=X", "GC=F"]  # spot first; futures fallback
TIMEFRAMES = ("1d", "4h", "1h", "15m")
LOCAL_TZ = "Asia/Karachi"
TG_LIMIT = 3900

CACHE_TTL = {"1d": 900, "1h": 90, "15m": 45}
NEWS_TTL = 600

NEWS_QUERIES = [
    "gold price when:2d",
    "Federal Reserve dollar Treasury yields when:2d",
]

_cache = {}
_cache_lock = threading.Lock()
_news_cache = {"t": 0.0, "items": []}

# =========================================================
# DATA
# =========================================================

def _normalise_yf_columns(df):
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    required = ["Open", "High", "Low", "Close"]
    if any(c not in df.columns for c in required):
        return None
    df = df[required].copy().dropna()
    if df.empty:
        return None
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    else:
        df.index = df.index.tz_convert("UTC")
    return df.sort_index()


def _download(symbol, interval, period):
    raw = yf.download(
        symbol,
        period=period,
        interval=interval,
        auto_adjust=False,
        progress=False,
        threads=False,
    )
    if raw is None or raw.empty:
        return None
    return _normalise_yf_columns(raw)


def _drop_possible_open_candle(df, interval):
    """Conservatively exclude the newest candle, which may still be forming."""
    if df is None or len(df) < 3:
        return df
    now = pd.Timestamp.now(tz="UTC")
    last = df.index[-1]

    if interval == "1d":
        # If the final daily candle is dated today, it is not a completed day.
        if last.date() >= now.date():
            return df.iloc[:-1]
        return df

    # Intraday feeds can include a currently forming candle.
    return df.iloc[:-1]


def get_data(interval, period):
    key = (interval, period)
    now = time.time()

    with _cache_lock:
        item = _cache.get(key)
        if item and now - item["time"] < CACHE_TTL.get(interval, 120):
            return item["data"], item["symbol"], False

    for symbol in SYMBOLS:
        try:
            df = _download(symbol, interval, period)
            df = _drop_possible_open_candle(df, interval)
            if df is not None and len(df) >= 30:
                with _cache_lock:
                    _cache[key] = {
                        "time": now,
                        "data": df,
                        "symbol": symbol,
                    }
                return df, symbol, False
        except Exception as exc:
            log.warning("Download failed for %s %s: %s", symbol, interval, exc)

    with _cache_lock:
        old = _cache.get(key)
    if old:
        log.warning("Serving stale cache for %s", key)
        return old["data"], old["symbol"], True

    return None, "unavailable", False


def get_h4_from_h1(h1):
    if h1 is None or h1.empty:
        return None

    # Right-closed/right-labelled buckets; incomplete latest bucket removed.
    h4 = h1.resample(
        "4h", label="right", closed="right", origin="start_day"
    ).agg({
        "Open": "first",
        "High": "max",
        "Low": "min",
        "Close": "last",
    }).dropna()

    if len(h4) > 1:
        h4 = h4.iloc[:-1]
    return h4 if not h4.empty else None


def get_market_data():
    daily, daily_symbol, daily_stale = get_data("1d", "2y")
    h1, h1_symbol, h1_stale = get_data("1h", "60d")
    m15, m15_symbol, m15_stale = get_data("15m", "60d")
    h4 = get_h4_from_h1(h1)

    if h1 is None or h4 is None or m15 is None:
        return None

    # Never silently translate futures candles into spot prices using one
    # current basis value. Report the source so the user can verify the feed.
    source = h1_symbol
    return {
        "1d": daily,
        "4h": h4,
        "1h": h1,
        "15m": m15,
        "source": source,
        "stale": daily_stale or h1_stale or m15_stale,
        "symbols": {
            "1d": daily_symbol,
            "1h": h1_symbol,
            "15m": m15_symbol,
        },
    }


def current_price(data):
    return float(data["1h"]["Close"].iloc[-1])


def fmt_time(ts):
    try:
        if ts.tzinfo is None:
            ts = ts.tz_localize("UTC")
        return ts.tz_convert(LOCAL_TZ).strftime("%d %b %Y %H:%M PKT")
    except Exception:
        return str(ts)


def stale_warning(df):
    if df is None or df.empty:
        return "⚠️ Candle data unavailable."
    age = (
        pd.Timestamp.now(tz="UTC") - df.index[-1]
    ).total_seconds() / 3600
    if age > 5:
        return f"⚠️ Latest completed candle is approximately {age:.1f} hours old."
    return ""


# =========================================================
# INDICATORS AND MARKET STRUCTURE
# =========================================================

def atr(df, period=14):
    previous = df["Close"].shift(1)
    tr = pd.concat([
        df["High"] - df["Low"],
        (df["High"] - previous).abs(),
        (df["Low"] - previous).abs(),
    ], axis=1).max(axis=1)
    return tr.rolling(period, min_periods=period).mean()


def confirmed_swings(df, window=3):
    """
    A pivot at i is only considered confirmed after `window` later candles.
    Return pivot price, pivot timestamp and confirmation timestamp.
    """
    if df is None or len(df) < 2 * window + 5:
        return [], []

    highs, lows = [], []
    h = df["High"].to_numpy()
    l = df["Low"].to_numpy()
    idx = df.index

    for i in range(window, len(df) - window):
        left_h = h[i-window:i]
        right_h = h[i+1:i+window+1]
        left_l = l[i-window:i]
        right_l = l[i+1:i+window+1]

        if h[i] > max(left_h) and h[i] >= max(right_h):
            highs.append({
                "price": float(h[i]),
                "time": idx[i],
                "confirmed": idx[i + window],
            })
        if l[i] < min(left_l) and l[i] <= min(right_l):
            lows.append({
                "price": float(l[i]),
                "time": idx[i],
                "confirmed": idx[i + window],
            })

    return highs, lows


def structure_state(df, window=3):
    highs, lows = confirmed_swings(df, window)
    if len(highs) < 2 or len(lows) < 2:
        return "INSUFFICIENT SWINGS", highs, lows

    hh = highs[-1]["price"] > highs[-2]["price"]
    hl = lows[-1]["price"] > lows[-2]["price"]
    lh = highs[-1]["price"] < highs[-2]["price"]
    ll = lows[-1]["price"] < lows[-2]["price"]

    if hh and hl:
        state = "BULLISH STRUCTURE (HH + HL)"
    elif lh and ll:
        state = "BEARISH STRUCTURE (LH + LL)"
    else:
        state = "MIXED / RANGE"
    return state, highs, lows


def cluster_levels(levels, tolerance):
    clusters = []
    for level in sorted(levels):
        if clusters and abs(level - clusters[-1]["price"]) <= tolerance:
            c = clusters[-1]
            c["count"] += 1
            c["sum"] += level
            c["price"] = c["sum"] / c["count"]
        else:
            clusters.append({"price": level, "count": 1, "sum": level})
    return clusters


def liquidity_levels(df, price, window=3):
    highs, lows = confirmed_swings(df, window)
    a = atr(df).iloc[-1]
    tolerance = max(float(a) * 0.12 if pd.notna(a) else 0, price * 0.00035)

    upper = cluster_levels([x["price"] for x in highs], tolerance)
    lower = cluster_levels([x["price"] for x in lows], tolerance)

    upper = [x for x in upper if x["price"] > price]
    lower = [x for x in lower if x["price"] < price]
    upper.sort(key=lambda x: x["price"])
    lower.sort(key=lambda x: x["price"], reverse=True)
    return upper[:4], lower[:4]


def detect_sweeps(df, window=3):
    """Educational sweep flags using previously confirmed swing levels."""
    highs, lows = confirmed_swings(df, window)
    if len(df) < 2:
        return []

    last = df.iloc[-1]
    prior_highs = [x["price"] for x in highs[:-1]]
    prior_lows = [x["price"] for x in lows[:-1]]
    events = []

    if prior_highs:
        level = max(prior_highs[-5:])
        if float(last["High"]) > level and float(last["Close"]) < level:
            events.append(("BUY-SIDE SWEEP CANDIDATE", level))
    if prior_lows:
        level = min(prior_lows[-5:])
        if float(last["Low"]) < level and float(last["Close"]) > level:
            events.append(("SELL-SIDE SWEEP CANDIDATE", level))
    return events


# =========================================================
# ORDER BLOCKS AND FAIR VALUE GAPS
# =========================================================

def find_order_blocks(df, price, limit=3):
    """
    Candidate OB:
    - last opposite-colour candle before a displacement candle;
    - displacement body >= 1.2 ATR;
    - displacement closes beyond the preceding local range;
    - candidate is discarded if a later close invalidates the zone.
    This is a heuristic, not proof of institutional orders.
    """
    if df is None or len(df) < 40:
        return []

    o = df["Open"].to_numpy()
    h = df["High"].to_numpy()
    l = df["Low"].to_numpy()
    c = df["Close"].to_numpy()
    av = atr(df).to_numpy()
    found = []

    for i in range(20, len(df) - 1):
        if not np.isfinite(av[i]) or av[i] <= 0:
            continue

        body = abs(c[i + 1] - o[i + 1])
        if body < 1.2 * av[i]:
            continue

        prior_high = np.max(h[max(0, i-10):i])
        prior_low = np.min(l[max(0, i-10):i])

        # Bullish displacement after a bearish candle
        if c[i] < o[i] and c[i + 1] > o[i + 1] and c[i + 1] > prior_high:
            low, high = float(l[i]), float(o[i])
            later_close = c[i + 2:]
            if later_close.size and np.any(later_close < low):
                continue
            later_low = l[i + 2:]
            tested = bool(later_low.size and np.any(later_low <= high))
            found.append({
                "type": "BULLISH", "low": low, "high": high,
                "time": df.index[i], "tested": tested, "kind": "OB",
            })

        # Bearish displacement after a bullish candle
        elif c[i] > o[i] and c[i + 1] < o[i + 1] and c[i + 1] < prior_low:
            low, high = float(o[i]), float(h[i])
            later_close = c[i + 2:]
            if later_close.size and np.any(later_close > high):
                continue
            later_high = h[i + 2:]
            tested = bool(later_high.size and np.any(later_high >= low))
            found.append({
                "type": "BEARISH", "low": low, "high": high,
                "time": df.index[i], "tested": tested, "kind": "OB",
            })

    return nearest_zones(found, price, limit)


def find_fvg(df, price, limit=3):
    """Three-candle imbalance; report partial/full mitigation separately."""
    if df is None or len(df) < 30:
        return []

    h = df["High"].to_numpy()
    l = df["Low"].to_numpy()
    av = atr(df).to_numpy()
    found = []

    for i in range(2, len(df)):
        if not np.isfinite(av[i]) or av[i] <= 0:
            continue
        min_gap = 0.15 * av[i]
        later_low = l[i + 1:]
        later_high = h[i + 1:]

        # Bullish gap: current low above high two candles earlier.
        if l[i] - h[i - 2] >= min_gap:
            low, high = float(h[i - 2]), float(l[i])
            fully_filled = bool(later_low.size and np.any(later_low <= low))
            if fully_filled:
                continue
            partial = bool(later_low.size and np.any(later_low < high))
            found.append({
                "type": "BULLISH", "low": low, "high": high,
                "time": df.index[i], "tested": partial, "kind": "FVG",
            })

        # Bearish gap: current high below low two candles earlier.
        elif l[i - 2] - h[i] >= min_gap:
            low, high = float(h[i]), float(l[i - 2])
            fully_filled = bool(later_high.size and np.any(later_high >= high))
            if fully_filled:
                continue
            partial = bool(later_high.size and np.any(later_high > low))
            found.append({
                "type": "BEARISH", "low": low, "high": high,
                "time": df.index[i], "tested": partial, "kind": "FVG",
            })

    return nearest_zones(found, price, limit)


def nearest_zones(zones, price, limit):
    relevant = [
        z for z in zones
        if (z["type"] == "BULLISH" and z["low"] < price)
        or (z["type"] == "BEARISH" and z["high"] > price)
    ]
    relevant.sort(
        key=lambda z: abs(price - (z["low"] + z["high"]) / 2)
    )
    return relevant[:limit * 2]


# =========================================================
# NEWS (KEYWORD HEURISTIC)
# =========================================================

_UP = r"(?:rise|rises|rising|gain|gains|jump|jumps|surge|surges|climb|climbs|rally|rallies|higher|advance|advances|rebound|rebounds)"
_DOWN = r"(?:fall|falls|falling|drop|drops|slip|slips|slide|slides|decline|declines|tumble|tumbles|lower|retreat|retreats|dip|dips|sink|sinks|slump|slumps)"
_GOLD = r"\b(?:gold|bullion|xau)\b"
_USD = r"\b(?:dollar|usd|greenback|dxy)\b"
_YIELD = r"\byields?\b"


def _has(subject, verbs, text):
    return bool(re.search(subject + r"[^.;:,]{0,45}?\b" + verbs + r"\b", text))


def score_headline(title):
    h = title.lower()
    score = 0
    score += int(_has(_GOLD, _UP, h))
    score -= int(_has(_GOLD, _DOWN, h))
    score += int(_has(_USD, _DOWN, h))
    score -= int(_has(_USD, _UP, h))
    score += int(_has(_YIELD, _DOWN, h))
    score -= int(_has(_YIELD, _UP, h))

    if re.search(r"\b(rate cuts?|dovish|safe[- ]haven)\b", h):
        score += 1
    if re.search(r"\b(rate hikes?|hawkish)\b", h):
        score -= 1
    return (score > 0) - (score < 0)


def fetch_feed(query):
    url = (
        "https://news.google.com/rss/search?q="
        + urllib.parse.quote_plus(query)
        + "&hl=en-US&gl=US&ceid=US:en"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=10) as response:
        root = ET.fromstring(response.read())

    output = []
    for item in root.findall(".//item")[:7]:
        title = unescape(item.findtext("title") or "").strip()
        if title:
            output.append(title)
    return output


def get_news():
    now = time.time()
    if now - _news_cache["t"] < NEWS_TTL and _news_cache["items"]:
        return _news_cache["items"]

    items, seen = [], set()
    for query in NEWS_QUERIES:
        try:
            for title in fetch_feed(query):
                key = title.casefold()
                if key not in seen:
                    seen.add(key)
                    items.append(title)
        except Exception as exc:
            log.warning("News feed error: %s", exc)

    if items:
        _news_cache.update(t=now, items=items[:12])
    return _news_cache["items"] if items else []


def news_analysis():
    headlines = get_news()
    scored = [(title, score_headline(title)) for title in headlines]
    net = sum(score for _, score in scored)

    if not scored:
        label = "UNAVAILABLE"
    elif net >= 3:
        label = "BULLISH LEAN"
    elif net <= -3:
        label = "BEARISH LEAN"
    else:
        label = "MIXED / UNCLEAR"
    return label, scored


# =========================================================
# MULTI-TIMEFRAME ANALYSIS
# =========================================================

def timeframe_report(df, name):
    if df is None or len(df) < 55:
        return {
            "name": name,
            "bias": "INSUFFICIENT DATA",
            "structure": "INSUFFICIENT SWINGS",
            "reasons": [],
        }

    close = float(df["Close"].iloc[-1])
    sma20 = float(df["Close"].rolling(20).mean().iloc[-1])
    sma50 = float(df["Close"].rolling(50).mean().iloc[-1])
    structure, _, _ = structure_state(df, 3)

    score = 0
    reasons = []

    if close > sma20:
        score += 1
        reasons.append("close above SMA20")
    else:
        score -= 1
        reasons.append("close below SMA20")

    if sma20 > sma50:
        score += 1
        reasons.append("SMA20 above SMA50")
    else:
        score -= 1
        reasons.append("SMA20 below SMA50")

    if "BULLISH" in structure:
        score += 1
    elif "BEARISH" in structure:
        score -= 1

    if score >= 2:
        bias = "BULLISH"
    elif score <= -2:
        bias = "BEARISH"
    else:
        bias = "NEUTRAL / MIXED"

    return {
        "name": name,
        "bias": bias,
        "structure": structure,
        "reasons": reasons,
    }


def multi_timeframe_analysis(data):
    reports = [
        timeframe_report(data["1d"], "1D"),
        timeframe_report(data["4h"], "4H"),
        timeframe_report(data["1h"], "1H"),
        timeframe_report(data["15m"], "15M"),
    ]

    score = 0
    weights = {"1D": 4, "4H": 3, "1H": 2, "15M": 1}
    for item in reports:
        if item["bias"] == "BULLISH":
            score += weights[item["name"]]
        elif item["bias"] == "BEARISH":
            score -= weights[item["name"]]

    if score >= 5:
        overall = "BULLISH LEAN"
    elif score <= -5:
        overall = "BEARISH LEAN"
    else:
        overall = "MIXED / RANGE"

    return overall, reports


def build_context(data):
    price = current_price(data)
    h1 = data["1h"]
    upper, lower = liquidity_levels(h1, price)
    obs = find_order_blocks(h1, price)
    fvgs = find_fvg(h1, price)
    overall, mtf = multi_timeframe_analysis(data)

    return {
        "price": price,
        "upper": upper,
        "lower": lower,
        "obs": obs,
        "fvgs": fvgs,
        "overall": overall,
        "mtf": mtf,
        "sweeps": detect_sweeps(data["15m"]),
        "last_time": h1.index[-1],
        "source": data["source"],
        "stale": data["stale"],
        "atr1h": float(atr(h1).iloc[-1]),
    }


# =========================================================
# FORMATTING
# =========================================================

DISCLAIMER = (
    "\n\n⚠️ Educational market-structure analysis only.\n"
    "OB/FVG/liquidity are algorithmic candidates, not confirmed institutional orders.\n"
    "News sentiment is keyword-based and may be wrong. Data can be delayed."
)


def fmt_levels(levels):
    if not levels:
        return "  Not identified"
    lines = []
    for item in levels:
        suffix = f" (cluster x{item['count']})" if item["count"] > 1 else ""
        lines.append(f"  • {item['price']:.2f}{suffix}")
    return "\n".join(lines)


def fmt_zones(zones, empty="No candidate zones found."):
    if not zones:
        return f"  {empty}"
    lines = []
    for z in zones:
        status = "PARTIALLY TESTED" if z["tested"] else "NOT YET TESTED"
        lines.append(
            f"  • {z['type']} {z['kind']}: {z['low']:.2f}–{z['high']:.2f}"
            f" | {fmt_time(z['time'])} | {status}"
        )
    return "\n".join(lines)


def fmt_mtf(reports):
    lines = []
    for item in reports:
        lines.append(
            f"• {item['name']}: {item['bias']} | {item['structure']}"
        )
    return "\n".join(lines)


def fmt_sweeps(sweeps):
    if not sweeps:
        return "  No recent sweep candidate detected."
    return "\n".join(
        f"  • {name} near {level:.2f}" for name, level in sweeps
    )


def get_context_or_message():
    data = get_market_data()
    if data is None:
        return None, "Market data unavailable. Please try again later."
    return build_context(data), None


# =========================================================
# REPORTS
# =========================================================

def report_start():
    return (
        "🥇 GOLD ANALYSIS BOT V3.2\n\n"
        "/price - Latest available price and data source\n"
        "/news - Headlines + keyword sentiment\n"
        "/bias - 1D/4H/1H/15M multi-timeframe bias\n"
        "/liquidity - Buy-side / sell-side liquidity candidates\n"
        "/ob - Order-block candidates\n"
        "/fvg - Fair-value-gap candidates\n"
        "/entry - Structure and confirmation checklist (no trade signal)\n"
        "/final - Complete SMC + ICT + liquidity report\n\n"
        "Educational analysis only."
    )


def report_price():
    data = get_market_data()
    if data is None:
        return "Market data unavailable right now."
    h1 = data["1h"]
    return (
        "💰 GOLD DATA CHECK\n\n"
        f"Yahoo source: {data['source']}\n"
        f"Latest completed 1H close: {float(h1['Close'].iloc[-1]):.2f}\n"
        f"Candle time: {fmt_time(h1.index[-1])}\n"
        f"Feed status: {'STALE CACHE' if data['stale'] else 'FRESH CACHE/DOWNLOAD'}\n"
        "Note: GC=F is futures data, not spot XAU/USD.\n"
        + (stale_warning(h1) or "")
    )


def report_news():
    label, scored = news_analysis()
    if not scored:
        return "News feed unavailable."
    icons = {1: "🟢", 0: "⚪", -1: "🔴"}
    lines = [f"📰 NEWS SENTIMENT: {label}", ""]
    lines.extend(
        f"{i}. {icons[score]} {headline}"
        for i, (headline, score) in enumerate(scored, 1)
    )
    lines.append("\nKeyword sentiment is not a verified fundamental assessment.")
    return "\n".join(lines)


def report_bias():
    data = get_market_data()
    if data is None:
        return "Market data unavailable."
    overall, reports = multi_timeframe_analysis(data)
    return (
        f"📊 MULTI-TIMEFRAME BIAS\n\nOverall: {overall}\n\n"
        + fmt_mtf(reports)
        + DISCLAIMER
    )


def report_liquidity():
    ctx, error = get_context_or_message()
    if error:
        return error
    return (
        f"💧 LIQUIDITY MAP\nPrice reference: {ctx['price']:.2f}\n\n"
        "BUY-SIDE LIQUIDITY (above price):\n"
        + fmt_levels(ctx["upper"])
        + "\n\nSELL-SIDE LIQUIDITY (below price):\n"
        + fmt_levels(ctx["lower"])
        + "\n\n15M SWEEP CHECK:\n"
        + fmt_sweeps(ctx["sweeps"])
        + DISCLAIMER
    )


def report_ob():
    ctx, error = get_context_or_message()
    if error:
        return error
    return (
        f"🧱 ORDER-BLOCK CANDIDATES\nPrice reference: {ctx['price']:.2f}\n\n"
        + fmt_zones(ctx["obs"])
        + "\n\nDetection uses displacement + local-range break + close invalidation."
        + DISCLAIMER
    )


def report_fvg():
    ctx, error = get_context_or_message()
    if error:
        return error
    return (
        f"⚡ FAIR VALUE GAPS\nPrice reference: {ctx['price']:.2f}\n\n"
        + fmt_zones(ctx["fvgs"])
        + "\n\nFully filled gaps are excluded; partially tested gaps are labelled."
        + DISCLAIMER
    )


def report_entry():
    ctx, error = get_context_or_message()
    if error:
        return error
    return (
        "🔎 TECHNICAL CONFIRMATION REVIEW\n\n"
        f"Current reference: {ctx['price']:.2f}\n"
        f"Multi-timeframe context: {ctx['overall']}\n\n"
        "TIMEFRAME ALIGNMENT:\n"
        + fmt_mtf(ctx["mtf"])
        + "\n\n15M LIQUIDITY SWEEP CANDIDATES:\n"
        + fmt_sweeps(ctx["sweeps"])
        + "\n\nNEARBY OB CANDIDATES:\n"
        + fmt_zones(ctx["obs"])
        + "\n\nNEARBY FVG CANDIDATES:\n"
        + fmt_zones(ctx["fvgs"])
        + "\n\nManual chart-study checklist:\n"
        "• Check whether a completed candle confirms a structure break (BOS/CHoCH).\n"
        "• Check whether a liquidity sweep is followed by displacement.\n"
        "• Check whether the relevant OB/FVG remains uninvalidated.\n"
        "• Treat conflicting timeframes as uncertainty, not confirmation."
        + DISCLAIMER
    )


def report_final():
    ctx, error = get_context_or_message()
    if error:
        return error

    news_label, _ = news_analysis()
    alignment = (
        "Both lean bullish" if "BULLISH" in ctx["overall"] and "BULLISH" in news_label
        else "Both lean bearish" if "BEARISH" in ctx["overall"] and "BEARISH" in news_label
        else "Mixed or not aligned"
    )

    warning = stale_warning(get_market_data()["1h"])
    return (
        "👑 GOLD ANALYSIS BOT V3.2 — FINAL REPORT\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        f"Price reference: {ctx['price']:.2f}\n"
        f"Data source: {ctx['source']}\n"
        f"Latest completed 1H candle: {fmt_time(ctx['last_time'])}\n"
        f"Overall multi-timeframe context: {ctx['overall']}\n"
        f"News sentiment: {news_label}\n"
        f"News/technical alignment: {alignment}\n"
        + (f"\n{warning}\n" if warning else "")
        + "\n📊 TIMEFRAME STRUCTURE:\n"
        + fmt_mtf(ctx["mtf"])
        + "\n\n💧 LIQUIDITY ABOVE:\n"
        + fmt_levels(ctx["upper"])
        + "\n\n💧 LIQUIDITY BELOW:\n"
        + fmt_levels(ctx["lower"])
        + "\n\n🧹 15M SWEEP CANDIDATES:\n"
        + fmt_sweeps(ctx["sweeps"])
        + "\n\n🧱 ORDER BLOCKS (1H):\n"
        + fmt_zones(ctx["obs"])
        + "\n\n⚡ FAIR VALUE GAPS (1H):\n"
        + fmt_zones(ctx["fvgs"])
        + "\n\n📰 NEWS NOTE:\n"
        "Headline scoring is a basic keyword heuristic; read the original stories."
        + DISCLAIMER
    )


# =========================================================
# TELEGRAM HANDLERS
# =========================================================

def split_text(message, limit=TG_LIMIT):
    parts = []
    while len(message) > limit:
        cut = message.rfind("\n", 0, limit)
        if cut < 1:
            cut = limit
        parts.append(message[:cut])
        message = message[cut:].lstrip("\n")
    if message:
        parts.append(message)
    return parts


def make_handler(func):
    async def handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
        message = update.effective_message
        if message is None:
            return
        try:
            await message.chat.send_action(ChatAction.TYPING)
        except Exception:
            pass

        try:
            result = await asyncio.to_thread(func)
        except Exception:
            log.exception("Command failed: %s", func.__name__)
            result = "⚠️ Analysis failed. Check logs and data connection."

        for part in split_text(result):
            await message.reply_text(part)
    return handler


async def on_error(update, context):
    log.error("Telegram error: %s", context.error)


COMMANDS = {
    "start": report_start,
    "help": report_start,
    "price": report_price,
    "news": report_news,
    "bias": report_bias,
    "liquidity": report_liquidity,
    "ob": report_ob,
    "fvg": report_fvg,
    "entry": report_entry,
    "final": report_final,
}


def main():
    token = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise ValueError("BOT_TOKEN environment variable is missing.")

    app = ApplicationBuilder().token(token).build()
    for command, function in COMMANDS.items():
        app.add_handler(CommandHandler(command, make_handler(function)))

    app.add_error_handler(on_error)
    log.info("Gold Analysis Bot V3.2 started.")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
