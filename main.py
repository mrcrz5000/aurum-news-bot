"""
GOLD ANALYSIS BOT V3.1
Educational market analysis only - NOT financial advice.

Requirements: see requirements.txt
Environment variable: BOT_TOKEN (or TELEGRAM_BOT_TOKEN)
"""

import asyncio
import io
import json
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
from matplotlib.figure import Figure
from matplotlib.patches import Patch, Rectangle

from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes

# ==========================================
# SETTINGS
# ==========================================

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("goldbot")

# First symbol = spot gold. Second = gold futures (fallback).
SYMBOLS = ["XAUUSD=X", "GC=F"]

NEWS_QUERIES = [
    "gold price when:2d",
    "Federal Reserve dollar Treasury yields when:2d",
]

CACHE_TTL = {"1h": 60, "1d": 900}  # seconds
NEWS_TTL = 600

# Live spot gold (XAU/USD) reference price: free, no API key.
SPOT_URL = "https://xaus.com/api/v1/spot?compact=1"
SPOT_TTL = 30  # seconds
MAX_BASIS = 80.0  # if futures-spot gap is bigger than this, do not trust it
TG_LIMIT = 4000  # Telegram max is 4096 characters per message
LOCAL_TZ = "Asia/Karachi"

_cache = {}
_cache_lock = threading.Lock()
_news_cache = {"t": 0, "items": []}
_spot_cache = {"t": 0, "data": None}


# ==========================================
# MARKET DATA (cached, with fallback symbol)
# ==========================================

def _download(symbol, interval, period):
    df = yf.download(
        symbol,
        period=period,
        interval=interval,
        auto_adjust=True,
        progress=False,
    )

    if df is None or df.empty:
        return None

    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

    need = ["Open", "High", "Low", "Close"]
    if any(c not in df.columns for c in need):
        return None

    df = df[need].dropna()
    return df if len(df) else None


def get_data(interval="1h", period="30d"):
    key = (interval, period)
    now = time.time()

    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit["t"] < CACHE_TTL.get(interval, 300):
            return hit["df"]

    for symbol in SYMBOLS:
        try:
            df = _download(symbol, interval, period)
        except Exception as e:
            log.warning("Download failed (%s): %s", symbol, e)
            continue

        if df is not None:
            with _cache_lock:
                _cache[key] = {"df": df, "t": now, "symbol": symbol}
            return df

    # Everything failed: use old data if we have any
    with _cache_lock:
        stale = _cache.get(key)

    if stale:
        log.warning("Using stale cache for %s", key)
        return stale["df"]

    return None


def last_source():
    with _cache_lock:
        hit = _cache.get(("1h", "30d"))
    return hit["symbol"] if hit else "unknown"


def get_spot():
    """
    Live spot gold price (XAU/USD) from a free public API.
    Returns {"price": float, "stale": bool, "age": seconds or None} or None.
    """
    now = time.time()

    if now - _spot_cache["t"] < SPOT_TTL and _spot_cache["data"]:
        return _spot_cache["data"]

    try:
        req = urllib.request.Request(
            SPOT_URL, headers={"User-Agent": "Mozilla/5.0 GoldAnalysisBot"}
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            j = json.loads(r.read().decode("utf-8"))

        price = j.get("spot_usd_oz")
        if price is None:
            price = (j.get("xau") or {}).get("price")
        price = float(price)

        state = j.get("data_state") or {}
        status = str(state.get("status", "")).lower()

        if price <= 0 or status == "unavailable":
            return None

        data = {
            "price": price,
            "stale": status == "stale" or bool(j.get("stale")),
            "age": state.get("age_seconds"),
        }
        _spot_cache.update(t=now, data=data)
        return data

    except Exception as e:
        log.warning("Spot price error: %s", e)
        return _spot_cache["data"] if now - _spot_cache["t"] < 300 else None


def fmt_time(ts):
    try:
        if ts.tzinfo is None:
            ts = ts.tz_localize("UTC")
        return ts.tz_convert(LOCAL_TZ).strftime("%d %b %H:%M")
    except Exception:
        return str(ts)


def stale_note(df):
    try:
        last = df.index[-1]
        if last.tzinfo is None:
            last = last.tz_localize("UTC")
        age_h = (pd.Timestamp.now(tz="UTC") - last).total_seconds() / 3600
        if age_h > 3:
            return (
                f"⚠️ Last candle is about {age_h:.0f}h old. "
                "Market may be closed (weekend/holiday) or data delayed."
            )
    except Exception:
        pass
    return ""


# ==========================================
# INDICATORS
# ==========================================

def atr(df, n=14):
    prev_close = df["Close"].shift(1)
    tr = pd.concat(
        [
            df["High"] - df["Low"],
            (df["High"] - prev_close).abs(),
            (df["Low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.rolling(n).mean()


def to_h4(h1):
    return (
        h1.resample("4h")
        .agg({"Open": "first", "High": "max", "Low": "min", "Close": "last"})
        .dropna()
    )


def find_swings(df, window=3):
    """Swing highs / lows in time order."""
    size = 2 * window + 1
    roll_max = df["High"].rolling(size, center=True).max()
    roll_min = df["Low"].rolling(size, center=True).min()

    highs = df["High"][df["High"] >= roll_max]
    lows = df["Low"][df["Low"] <= roll_min]

    return [float(x) for x in highs], [float(x) for x in lows]


def cluster_levels(levels, tol):
    """Merge nearby levels. More touches = stronger liquidity pool."""
    out = []
    for lv in sorted(levels):
        if out and abs(lv - out[-1]["price"]) <= tol:
            c = out[-1]
            c["n"] += 1
            c["sum"] += lv
            c["price"] = c["sum"] / c["n"]
        else:
            out.append({"price": lv, "n": 1, "sum": lv})
    return out


# ==========================================
# EMPLOYEE 1: NEWS
# ==========================================

_UP = (
    r"(?:rise|rises|rising|gain|gains|gained|jump|jumps|surge|surges|climb|"
    r"climbs|rally|rallies|higher|advance|advances|rebound|rebounds|record)"
)
_DOWN = (
    r"(?:fall|falls|falling|drop|drops|slip|slips|slide|slides|decline|"
    r"declines|tumble|tumbles|lower|retreat|retreats|dip|dips|sink|sinks|"
    r"slump|slumps)"
)
_GOLD = r"\b(?:gold|bullion|xau)\b"
_USD = r"\b(?:dollar|usd|greenback|dxy)\b"
_YLD = r"\byields?\b"


def _has(subject, verbs, text):
    return bool(re.search(subject + r"[^.;:,]{0,40}?\b" + verbs + r"\b", text))


def score_headline(title):
    h = title.lower()
    s = 0

    # Gold itself
    s += _has(_GOLD, _UP, h)
    s -= _has(_GOLD, _DOWN, h)
    # Dollar and yields move opposite to gold
    s += _has(_USD, _DOWN, h)
    s -= _has(_USD, _UP, h)
    s += _has(_YLD, _DOWN, h)
    s -= _has(_YLD, _UP, h)

    # Policy phrases
    if re.search(r"rate cuts?|dovish|safe[- ]haven", h):
        s += 1
    if re.search(r"rate hikes?|hawkish", h):
        s -= 1

    return (s > 0) - (s < 0)  # -1, 0, +1


def _fetch_feed(query):
    url = (
        "https://news.google.com/rss/search?q="
        + urllib.parse.quote_plus(query)
        + "&hl=en-US&gl=US&ceid=US:en"
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})

    with urllib.request.urlopen(req, timeout=10) as r:
        root = ET.fromstring(r.read())

    titles = []
    for item in root.findall(".//item")[:6]:
        t = unescape(item.findtext("title") or "").strip()
        if t:
            titles.append(t)
    return titles


def get_news():
    now = time.time()
    if now - _news_cache["t"] < NEWS_TTL and _news_cache["items"]:
        return _news_cache["items"]

    items, seen = [], set()

    for q in NEWS_QUERIES:
        try:
            for t in _fetch_feed(q):
                key = t.lower()
                if key not in seen:
                    seen.add(key)
                    items.append(t)
        except Exception as e:
            log.warning("News error (%s): %s", q, e)

    if items:
        _news_cache.update(t=now, items=items[:10])

    return _news_cache["items"] if items else []


def news_analysis():
    headlines = get_news()
    scored = [(h, score_headline(h)) for h in headlines]
    net = sum(s for _, s in scored)

    if net >= 2:
        direction = "BULLISH"
    elif net <= -2:
        direction = "BEARISH"
    elif net == 1:
        direction = "SLIGHTLY BULLISH"
    elif net == -1:
        direction = "SLIGHTLY BEARISH"
    else:
        direction = "NEUTRAL / UNCLEAR"

    return direction, scored


# ==========================================
# EMPLOYEE 2: MARKET BIAS
# ==========================================

def compute_bias():
    daily = get_data("1d", "6mo")
    h1 = get_data("1h", "30d")

    if daily is None or h1 is None:
        return "DATA UNAVAILABLE", []

    h4 = to_h4(h1)

    if len(daily) < 55 or len(h4) < 30:
        return "INSUFFICIENT DATA", []

    score = 0
    reasons = []

    d_close = float(daily["Close"].iloc[-1])
    sma20 = float(daily["Close"].rolling(20).mean().iloc[-1])
    sma50 = float(daily["Close"].rolling(50).mean().iloc[-1])

    if d_close > sma20:
        score += 1
        reasons.append("Daily close above SMA20 (+1)")
    else:
        score -= 1
        reasons.append("Daily close below SMA20 (-1)")

    if sma20 > sma50:
        score += 1
        reasons.append("Daily SMA20 above SMA50 (+1)")
    else:
        score -= 1
        reasons.append("Daily SMA20 below SMA50 (-1)")

    ema21 = float(h4["Close"].ewm(span=21, adjust=False).mean().iloc[-1])
    if float(h4["Close"].iloc[-1]) > ema21:
        score += 1
        reasons.append("4H close above EMA21 (+1)")
    else:
        score -= 1
        reasons.append("4H close below EMA21 (-1)")

    highs, lows = find_swings(h4, window=2)
    if len(highs) >= 2 and len(lows) >= 2:
        hh = highs[-1] > highs[-2]
        hl = lows[-1] > lows[-2]
        if hh and hl:
            score += 1
            reasons.append("4H structure: higher highs + higher lows (+1)")
        elif (not hh) and (not hl):
            score -= 1
            reasons.append("4H structure: lower highs + lower lows (-1)")
        else:
            reasons.append("4H structure: mixed (0)")

    if score >= 3:
        label = "BULLISH"
    elif score >= 1:
        label = "MILD BULLISH"
    elif score <= -3:
        label = "BEARISH"
    elif score <= -1:
        label = "MILD BEARISH"
    else:
        label = "SIDEWAYS"

    return label, reasons


def bias_dir(label):
    if "BULLISH" in label:
        return 1
    if "BEARISH" in label:
        return -1
    return 0


# ==========================================
# EMPLOYEE 3 / 4: LIQUIDITY, ORDER BLOCKS, FVG
# ==========================================

def find_order_blocks(df, price, per_side=2):
    """
    Candidate order blocks (unmitigated only):
    - Bullish: last bearish candle before a strong bullish displacement candle.
    - Bearish: last bullish candle before a strong bearish displacement candle.
    A zone is dropped once price CLOSES through it.
    """
    if df is None or len(df) < 30:
        return []

    o = df["Open"].to_numpy()
    h = df["High"].to_numpy()
    l = df["Low"].to_numpy()
    c = df["Close"].to_numpy()
    a = atr(df).to_numpy()
    n = len(df)

    found = []

    for i in range(14, n - 1):
        if np.isnan(a[i]) or a[i] == 0:
            continue

        if abs(c[i] - o[i]) == 0:
            continue

        # Displacement candle must be strong relative to normal volatility
        if abs(c[i + 1] - o[i + 1]) < 1.2 * a[i]:
            continue

        later_c = c[i + 2:]
        later_l = l[i + 2:]
        later_h = h[i + 2:]

        if c[i] < o[i] and c[i + 1] > o[i + 1] and c[i + 1] > h[i]:
            low, high = float(l[i]), float(o[i])
            if later_c.size and (later_c < low).any():
                continue
            tested = bool(later_l.size and (later_l <= high).any())
            found.append(
                {"type": "BULLISH", "low": low, "high": high,
                 "time": df.index[i], "tested": tested, "kind": "OB"}
            )

        elif c[i] > o[i] and c[i + 1] < o[i + 1] and c[i + 1] < l[i]:
            low, high = float(o[i]), float(h[i])
            if later_c.size and (later_c > high).any():
                continue
            tested = bool(later_h.size and (later_h >= low).any())
            found.append(
                {"type": "BEARISH", "low": low, "high": high,
                 "time": df.index[i], "tested": tested, "kind": "OB"}
            )

    return _nearest(found, price, per_side)


def find_fvg(df, price, per_side=2):
    """Unfilled fair value gaps (3-candle imbalance), ignoring tiny gaps."""
    if df is None or len(df) < 30:
        return []

    h = df["High"].to_numpy()
    l = df["Low"].to_numpy()
    a = atr(df).to_numpy()
    n = len(df)

    found = []

    for i in range(2, n):
        if np.isnan(a[i]) or a[i] == 0:
            continue

        min_gap = 0.2 * a[i]
        later_l = l[i + 1:]
        later_h = h[i + 1:]

        # Bullish FVG
        if l[i] - h[i - 2] >= min_gap:
            low, high = float(h[i - 2]), float(l[i])
            if later_l.size and (later_l <= low).any():
                continue  # fully filled
            partial = bool(later_l.size and (later_l < high).any())
            found.append(
                {"type": "BULLISH", "low": low, "high": high,
                 "time": df.index[i - 1], "tested": partial, "kind": "FVG"}
            )

        # Bearish FVG
        elif l[i - 2] - h[i] >= min_gap:
            low, high = float(h[i]), float(l[i - 2])
            if later_h.size and (later_h >= high).any():
                continue  # fully filled
            partial = bool(later_h.size and (later_h > low).any())
            found.append(
                {"type": "BEARISH", "low": low, "high": high,
                 "time": df.index[i - 1], "tested": partial, "kind": "FVG"}
            )

    return _nearest(found, price, per_side)


def _nearest(zones, price, per_side):
    bulls = [z for z in zones if z["type"] == "BULLISH" and z["low"] < price]
    bears = [z for z in zones if z["type"] == "BEARISH" and z["high"] > price]

    def dist(z):
        return abs(price - (z["low"] + z["high"]) / 2)

    bulls.sort(key=dist)
    bears.sort(key=dist)
    return bulls[:per_side] + bears[:per_side]


def gather():
    """Compute everything once from cached data."""
    h1 = get_data("1h", "30d")

    if h1 is None or len(h1) < 60:
        return None

    # If data comes from futures (GC=F), shift every candle so that
    # all levels/zones match live SPOT gold (what brokers show as XAUUSD).
    basis = 0.0
    spot = get_spot()
    futures_close = float(h1["Close"].iloc[-1])
    source = last_source()
    adjusted = False

    if spot and source == "GC=F":
        gap = futures_close - spot["price"]
        if abs(gap) <= MAX_BASIS:
            h1 = h1 - gap  # copy; cached original stays untouched
            basis = gap
            adjusted = True
        else:
            log.warning("Futures-spot gap %.2f too large, not adjusting", gap)

    price = float(h1["Close"].iloc[-1])

    a = atr(h1).iloc[-1]
    a = float(a) if pd.notna(a) else price * 0.003

    highs, lows = find_swings(h1, window=3)
    tol = price * 0.0005

    upper = [c for c in cluster_levels(highs, tol) if c["price"] > price]
    lower = [c for c in cluster_levels(lows, tol) if c["price"] < price]
    upper.sort(key=lambda c: c["price"])
    lower.sort(key=lambda c: -c["price"])

    return {
        "h1": h1,
        "price": price,
        "spot": spot,
        "source": source,
        "basis": basis,
        "adjusted": adjusted,
        "atr": a,
        "upper": upper[:3],
        "lower": lower[:3],
        "obs": find_order_blocks(h1, price),
        "fvgs": find_fvg(h1, price),
    }


# ---------- formatting helpers ----------

def fmt_levels(levels):
    if not levels:
        return "  Not identified"
    lines = []
    for c in levels:
        extra = f"  (equal levels x{c['n']})" if c["n"] > 1 else ""
        lines.append(f"  • {c['price']:.2f}{extra}")
    return "\n".join(lines)


def fmt_zones(zones, empty):
    if not zones:
        return f"  {empty}"
    lines = []
    for z in zones:
        flag = " [tested]" if z["tested"] else " [fresh]"
        lines.append(
            f"  • {z['type']} {z['kind']}: {z['low']:.2f} - {z['high']:.2f}"
            f"  ({fmt_time(z['time'])}){flag}"
        )
    return "\n".join(lines)


def price_tag(ctx):
    if ctx.get("adjusted"):
        return " (spot-adjusted)"
    if ctx.get("source") == "GC=F":
        return " (FUTURES, not adjusted)"
    return ""


def price_block(ctx):
    spot = ctx.get("spot")
    lines = []

    if ctx.get("adjusted"):
        lines.append(f"💰 GOLD (spot): {ctx['price']:.2f}")
        lines.append(
            f"🔧 Data is futures (GC=F); all levels shifted {-ctx['basis']:+.2f} to match spot."
        )
    elif ctx.get("source") == "GC=F":
        lines.append(f"💰 GOLD (FUTURES GC=F): {ctx['price']:.2f}")
        lines.append(
            "⚠️ Spot feed unavailable. Futures are usually higher than broker "
            "XAUUSD, and levels are NOT adjusted."
        )
    else:
        lines.append(f"💰 GOLD (spot): {ctx['price']:.2f}  ({ctx['source']})")

    if spot:
        if not ctx.get("adjusted"):
            lines.append(f"📡 Live spot ref: {spot['price']:.2f}")
        if spot.get("stale"):
            lines.append("⚠️ Spot feed looks stale.")

    return "\n".join(lines) + "\n"


def liquidity_text(ctx):
    return (
        "BUY-SIDE (above price):\n" + fmt_levels(ctx["upper"])
        + "\n\nSELL-SIDE (below price):\n" + fmt_levels(ctx["lower"])
    )


# ==========================================
# EMPLOYEE 5: SCENARIO PLAN
# ==========================================

def build_plan(ctx, bias):
    price, a = ctx["price"], ctx["atr"]
    side = bias_dir(bias)

    if side == 0:
        return "No clear bias. WAIT - no scenario is built in unclear conditions."

    zones = ctx["obs"] + ctx["fvgs"]

    if side > 0:
        cands = [z for z in zones if z["type"] == "BULLISH"]
        if not cands:
            return "Bullish bias, but no valid bullish zone nearby. WAIT for a pullback."
        z = min(cands, key=lambda z: abs(price - (z["low"] + z["high"]) / 2))
        entry = (z["low"] + z["high"]) / 2
        stop = z["low"] - 0.5 * a
        risk = entry - stop
        targets = [c["price"] for c in ctx["upper"] if c["price"] > entry][:2]
        name, direction = "BUY", 1
    else:
        cands = [z for z in zones if z["type"] == "BEARISH"]
        if not cands:
            return "Bearish bias, but no valid bearish zone nearby. WAIT for a pullback."
        z = min(cands, key=lambda z: abs(price - (z["low"] + z["high"]) / 2))
        entry = (z["low"] + z["high"]) / 2
        stop = z["high"] + 0.5 * a
        risk = stop - entry
        targets = [c["price"] for c in ctx["lower"] if c["price"] < entry][:2]
        name, direction = "SELL", -1

    if risk <= 0:
        return "Zone is too thin to build a sensible scenario. WAIT."

    lines = [
        f"{name} scenario (conditional - NOT a signal):",
        f"  Watch zone : {z['low']:.2f} - {z['high']:.2f} ({z['kind']})",
        f"  Ref. entry : {entry:.2f} (zone midpoint)",
        f"  Ref. stop  : {stop:.2f} (zone edge + 0.5 ATR)",
        f"  Risk       : {risk:.2f} points per 1 oz",
    ]

    if targets:
        for i, t in enumerate(targets, 1):
            rr = (t - entry) * direction / risk
            lines.append(f"  Target {i}   : {t:.2f}  (R:R ~ 1:{rr:.1f})")
    else:
        t = entry + direction * 2 * risk
        lines.append(f"  Target     : no liquidity level found, 2R ref = {t:.2f}")

    lines += [
        "",
        "How to use it:",
        "  1) Do nothing until price actually reaches the zone.",
        "  2) Look for confirmation on a lower timeframe (5m-15m rejection or structure shift).",
        f"  3) Scenario is invalid if H1 closes beyond {stop:.2f}.",
        "  4) Never risk more than you can afford to lose.",
    ]
    return "\n".join(lines)


# ==========================================
# REPORTS (one per command)
# ==========================================

NO_DATA = "Market data unavailable right now. Please try again in a minute."

DISCLAIMER = (
    "⚠️ Educational analysis only, not financial advice.\n"
    "⚠️ Zones are candidates, not confirmed institutional orders.\n"
    "⚠️ News sentiment is keyword-based, not verified fundamental analysis.\n"
    "⚠️ Validate everything on the chart. Data may be delayed."
)


def report_news():
    direction, scored = news_analysis()

    if not scored:
        return "News unavailable right now."

    icon = {1: "🟢", -1: "🔴", 0: "⚪"}
    msg = f"📰 NEWS REPORT\n\nSentiment: {direction}\n\n"

    for i, (h, s) in enumerate(scored, 1):
        msg += f"{i}. {icon[s]} {h}\n\n"

    msg += "🟢 gold-positive  🔴 gold-negative  ⚪ neutral/unclear"
    return msg


def report_bias():
    label, reasons = compute_bias()
    msg = f"📊 MARKET BIAS\n\n{label}\n"
    if reasons:
        msg += "\nWhy:\n" + "\n".join(f"  • {r}" for r in reasons)
    return msg


def report_liquidity():
    ctx = gather()
    if ctx is None:
        return NO_DATA
    return (
        f"💧 LIQUIDITY REPORT\n\nPrice: {ctx['price']:.2f}{price_tag(ctx)}\n\n"
        f"{liquidity_text(ctx)}"
    )


def report_ob():
    ctx = gather()
    if ctx is None:
        return NO_DATA
    return (
        f"🧱 ORDER BLOCK REPORT\n\nPrice: {ctx['price']:.2f}{price_tag(ctx)}\n\n"
        + fmt_zones([z for z in ctx["obs"]], "No valid candidate OB nearby.")
        + "\n\n(Only unmitigated zones are shown.)"
    )


def report_fvg():
    ctx = gather()
    if ctx is None:
        return NO_DATA
    return (
        f"⚡ FVG REPORT\n\nPrice: {ctx['price']:.2f}{price_tag(ctx)}\n\n"
        + fmt_zones(ctx["fvgs"], "No unfilled FVG nearby.")
        + "\n\n(Only unfilled gaps are shown.)"
    )


def report_entry():
    ctx = gather()
    if ctx is None:
        return NO_DATA

    bias, _ = compute_bias()

    return (
        "🎯 TECHNICAL ANALYSIS + SCENARIO\n\n"
        f"Price: {ctx['price']:.2f}{price_tag(ctx)}   ATR(1H): {ctx['atr']:.2f}\n"
        f"Bias : {bias}\n\n"
        "ORDER BLOCKS:\n" + fmt_zones(ctx["obs"], "None nearby") + "\n\n"
        "FAIR VALUE GAPS:\n" + fmt_zones(ctx["fvgs"], "None nearby") + "\n\n"
        "LIQUIDITY:\n" + liquidity_text(ctx) + "\n\n"
        "━━━━━━━━━━━━━━━━━━\n"
        + build_plan(ctx, bias) + "\n\n"
        + DISCLAIMER
    )


def report_final():
    ctx = gather()
    if ctx is None:
        return NO_DATA

    bias, reasons = compute_bias()
    news_dir, scored = news_analysis()

    b, n = bias_dir(bias), 0
    if "BULLISH" in news_dir:
        n = 1
    elif "BEARISH" in news_dir:
        n = -1

    if b != 0 and n != 0 and b == n:
        alignment = "ALIGNED (bias and news agree)"
    elif b != 0 and n != 0 and b != n:
        alignment = "CONFLICT (bias and news disagree - lower confidence)"
    else:
        alignment = "PARTIAL / UNCLEAR"

    last_ts = ctx["h1"].index[-1]

    msg = (
        "👑 MANAGER FINAL REPORT\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        + price_block(ctx)
        + f"🕒 Last candle: {fmt_time(last_ts)} PKT\n"
    )

    note = stale_note(ctx["h1"])
    if note:
        msg += note + "\n"

    msg += (
        f"\n📰 NEWS: {news_dir}\n"
        f"📊 BIAS: {bias}\n"
        f"🤝 ALIGNMENT: {alignment}\n\n"
        "💧 LIQUIDITY:\n" + liquidity_text(ctx) + "\n\n"
        "🧱 ORDER BLOCKS:\n" + fmt_zones(ctx["obs"], "None nearby") + "\n\n"
        "⚡ FAIR VALUE GAPS:\n" + fmt_zones(ctx["fvgs"], "None nearby") + "\n\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "🎯 SCENARIO:\n" + build_plan(ctx, bias) + "\n\n"
        + DISCLAIMER
    )

    return msg


def report_price():
    ctx = gather()
    spot = get_spot()

    if ctx is None and spot is None:
        return NO_DATA

    lines = ["💰 GOLD PRICE CHECK", ""]

    if spot:
        tag = "  [STALE]" if spot.get("stale") else ""
        lines.append(f"Live spot (XAU/USD): {spot['price']:.2f}{tag}")
    else:
        lines.append("Live spot feed: unavailable")

    if ctx:
        raw = ctx["price"] + ctx["basis"]  # last close straight from Yahoo
        lines.append(f"Yahoo {ctx['source']} last close: {raw:.2f}")
        if spot:
            lines.append(f"Gap (Yahoo - spot): {raw - spot['price']:+.2f}")
        lines.append(f"Last 1H candle: {fmt_time(ctx['h1'].index[-1])} PKT")

        note = stale_note(ctx["h1"])
        if note:
            lines.append(note)

    lines += [
        "",
        "Broker XAUUSD can differ from spot by about 0.3-1.5 points (spread/feed).",
        "Yahoo futures (GC=F) are normally higher than spot by roughly 10-25 points.",
    ]
    return "\n".join(lines)


def report_start():
    return (
        "🥇 GOLD ANALYSIS BOT V3.1\n\n"
        "/price - Live price check (spot vs futures)\n"
        "/chart - OB aur FVG ka chart (tasveer)\n"
        "/news - News + sentiment\n"
        "/bias - Market bias (with reasons)\n"
        "/liquidity - Liquidity levels\n"
        "/ob - Order blocks\n"
        "/fvg - Fair value gaps\n"
        "/entry - Technical analysis + scenario\n"
        "/final - Full manager report\n\n"
        "Educational use only. Not financial advice."
    )


# ==========================================
# TELEGRAM
# ==========================================

# ==========================================
# CHART (tasveer) - OB aur FVG ke dabbay
# ==========================================

CHART_GREEN = "#16a34a"  # Tezi (bullish)
CHART_RED = "#dc2626"    # Mandi (bearish)


def _axis_time(ts):
    try:
        if ts.tzinfo is None:
            ts = ts.tz_localize("UTC")
        return ts.tz_convert(LOCAL_TZ).strftime("%d/%m %H:%M")
    except Exception:
        return str(ts)


def build_chart(bars=120):
    """
    H1 candlestick chart + OB/FVG dabbay.
    Hara = Tezi zone, Lal = Mandi zone. Saara likha hua Roman Urdu mein.
    Returns (png_bytes, caption) ya None agar data na mile.
    """
    ctx = gather()
    if ctx is None:
        return None

    df = ctx["h1"].tail(bars)
    n = len(df)

    o = df["Open"].to_numpy()
    h = df["High"].to_numpy()
    l = df["Low"].to_numpy()
    c = df["Close"].to_numpy()
    x = np.arange(n)

    fig = Figure(figsize=(12, 7), dpi=150)
    ax = fig.add_subplot(111)

    y_lo, y_hi = float(l.min()), float(h.max())
    pad = (y_hi - y_lo) * 0.12
    view_lo, view_hi = y_lo - pad, y_hi + pad
    right_margin = 26  # label ke liye khali jagah

    # ---- zones (candles ke peechay) ----
    drawn, hidden = 0, 0
    for z in ctx["obs"] + ctx["fvgs"]:
        if z["high"] < view_lo or z["low"] > view_hi:
            hidden += 1
            continue

        color = CHART_GREEN if z["type"] == "BULLISH" else CHART_RED
        side = "Bullish" if z["type"] == "BULLISH" else "Bearish"

        x0 = int(df.index.searchsorted(z["time"]))
        x0 = max(0, min(x0, n - 1))
        x_end = n - 0.5 + right_margin

        ax.add_patch(
            Rectangle(
                (x0 - 0.5, z["low"]),
                x_end - (x0 - 0.5),
                z["high"] - z["low"],
                facecolor=color,
                alpha=0.22,
                edgecolor=color,
                linewidth=1.2,
                linestyle="-" if z["kind"] == "OB" else "--",
                zorder=1,
            )
        )
        ax.text(
            n + 0.5,
            (z["low"] + z["high"]) / 2,
            f"{side} {z['kind']}  {z['low']:.1f}-{z['high']:.1f}",
            color=color,
            fontsize=8,
            fontweight="bold",
            va="center",
            ha="left",
            zorder=5,
        )
        drawn += 1

    # ---- candles ----
    up = c >= o
    ax.vlines(x, l, h, color="black", linewidth=0.8, zorder=3)
    body_h = np.maximum(np.abs(c - o), (y_hi - y_lo) * 0.0015)
    ax.bar(
        x,
        body_h,
        bottom=np.minimum(o, c),
        width=0.65,
        color=np.where(up, "white", "black"),
        edgecolor="black",
        linewidth=0.7,
        zorder=4,
    )

    # ---- maujooda qeemat ----
    price = ctx["price"]
    ax.axhline(price, color="#2563eb", linestyle="--", linewidth=1, zorder=2)
    ax.text(
        0.5,
        price,
        f" Price {price:.2f} ",
        color="#2563eb",
        fontsize=9,
        fontweight="bold",
        va="bottom",
        ha="left",
        bbox=dict(facecolor="white", edgecolor="none", alpha=0.85, pad=1.5),
        zorder=6,
    )

    # ---- axis, title, legend ----
    ax.set_xlim(-1, n + right_margin)
    ax.set_ylim(view_lo, view_hi)

    ticks = np.unique(np.linspace(0, n - 1, 8).astype(int))
    ax.set_xticks(ticks)
    ax.set_xticklabels([_axis_time(df.index[i]) for i in ticks], fontsize=8)

    ax.set_title("Gold (XAUUSD) - H1 Chart", fontsize=13, fontweight="bold")
    ax.set_xlabel("Time (Pakistan)")
    ax.set_ylabel("Price (USD)")
    ax.grid(True, alpha=0.25)

    ax.legend(
        handles=[
            Patch(facecolor=CHART_GREEN, edgecolor=CHART_GREEN, alpha=0.4,
                  label="Bullish zone (hara box)"),
            Patch(facecolor=CHART_RED, edgecolor=CHART_RED, alpha=0.4,
                  label="Bearish zone (lal box)"),
        ],
        loc="upper left",
        fontsize=9,
        framealpha=0.9,
    )

    fig.subplots_adjust(bottom=0.2)  # neeche likhai ke liye jagah

    fig.text(
        0.5,
        0.01,
        "Solid line wala box OB hai\nDashed line wala box FVG hai\nSirf taleemi tajzia hai, trading mashwara nahi",
        ha="center",
        fontsize=8,
        color="gray",
    )

    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight")

    caption = (
        "📈 Gold (XAUUSD) - H1 Chart\n"
        f"Price: {price:.2f}\n\n"
        "🟩 Green box = Bullish zone\n"
        "Bullish ka matlab qeemat upar jaye gi\n\n"
        "🟥 Red box = Bearish zone\n"
        "Bearish ka matlab qeemat neeche aaye gi\n\n"
        "Solid line wala box OB hai\n"
        "Dashed line wala box FVG hai\n\n"
        "Time Pakistan ka hai"
    )

    if drawn == 0:
        caption += "\n\nAbhi price ke qareeb koi zone nahi mila"
    if hidden:
        caption += f"\n{hidden} zone chart ki range se bahar hain"
    if ctx["source"] == "GC=F" and not ctx["adjusted"]:
        caption += "\n\n⚠️ Price futures ki hai, spot nahi"
        caption += "\nLevels mein farq ho sakta hai"

    caption += "\n\n⚠️ Sirf taleemi tajzia hai"
    caption += "\nTrading mashwara nahi"

    return buf.getvalue(), caption


async def chart_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if msg is None:
        return

    try:
        await msg.chat.send_action(ChatAction.UPLOAD_PHOTO)
    except Exception:
        pass

    try:
        result = await asyncio.to_thread(build_chart)
    except Exception:
        log.exception("Chart error")
        await msg.reply_text(
            "⚠️ Chart banane mein masla aaya\n"
            "Thori dair baad dobara koshish karein"
        )
        return

    if result is None:
        await msg.reply_text(
            "Market ka data abhi mojood nahi\n"
            "Aik minute baad dobara koshish karein"
        )
        return

    png, caption = result
    await msg.reply_photo(photo=png, caption=caption)


def split_text(text, limit=TG_LIMIT):
    parts = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut <= 0:
            cut = limit
        parts.append(text[:cut])
        text = text[cut:].lstrip("\n")
    parts.append(text)
    return parts


def make_handler(func):
    async def handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
        msg = update.effective_message
        if msg is None:
            return

        try:
            await msg.chat.send_action(ChatAction.TYPING)
        except Exception:
            pass

        try:
            # Heavy work runs in a thread so the bot never freezes
            text = await asyncio.to_thread(func)
        except Exception:
            log.exception("Handler error in %s", func.__name__)
            text = "⚠️ Something went wrong. Please try again in a minute."

        for part in split_text(text):
            await msg.reply_text(part)

    return handler


async def on_error(update, context: ContextTypes.DEFAULT_TYPE):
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
        raise ValueError("BOT_TOKEN environment variable missing.")

    app = ApplicationBuilder().token(token).build()

    for name, func in COMMANDS.items():
        app.add_handler(CommandHandler(name, make_handler(func)))

    app.add_handler(CommandHandler("chart", chart_handler))

    app.add_error_handler(on_error)

    log.info("Gold Analysis Bot V3.1 started!")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
