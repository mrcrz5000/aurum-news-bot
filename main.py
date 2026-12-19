"""
GOLD ANALYSIS BOT V3.2
Sirf taleemi tajzia hai, trading mashwara nahi.

Requirements: requirements.txt dekhein
Environment variable: BOT_TOKEN (ya TELEGRAM_BOT_TOKEN)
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
from matplotlib.lines import Line2D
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

# Pehla symbol = Spot gold. Doosra = Futures (backup).
SYMBOLS = ["XAUUSD=X", "GC=F"]

NEWS_QUERIES = [
    "gold price when:2d",
    "Federal Reserve dollar Treasury yields when:2d",
]

CACHE_TTL = {"1h": 60, "1d": 900}  # seconds
NEWS_TTL = 600

# Live Spot Gold (XAU/USD) ki reference Price: free, API key nahi chahiye
SPOT_URL = "https://xaus.com/api/v1/spot?compact=1"
SPOT_TTL = 30  # seconds
MAX_BASIS = 80.0  # Futures aur Spot ka farq is se zyada ho to yaqeen nahi

TG_LIMIT = 4000  # Telegram ki hadd 4096 hai
LOCAL_TZ = "Asia/Karachi"

_cache = {}
_cache_lock = threading.Lock()
_news_cache = {"t": 0, "items": []}
_spot_cache = {"t": 0, "data": None}


# ==========================================
# MARKET DATA (cache + backup symbol)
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

    # Sab fail ho jaye to purana data istemal karein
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
    Live Spot Gold (XAU/USD) ki Price, free public API se.
    Returns {"price": float, "stale": bool, "age": seconds ya None} ya None.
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
                f"⚠️ Aakhri candle {age_h:.0f} ghantay purani hai\n"
                "Market band ho sakti hai (weekend ya holiday)\n"
                "Ya data late ho sakta hai"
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
    """Swing High aur Swing Low, waqt ki tarteeb mein."""
    size = 2 * window + 1
    roll_max = df["High"].rolling(size, center=True).max()
    roll_min = df["Low"].rolling(size, center=True).min()

    highs = df["High"][df["High"] >= roll_max]
    lows = df["Low"][df["Low"] <= roll_min]

    return [float(x) for x in highs], [float(x) for x in lows]


def cluster_levels(levels, tol):
    """Qareeb levels ko jor dein. Zyada touch = mazboot Liquidity."""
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
# NEWS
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

    # Gold khud
    s += _has(_GOLD, _UP, h)
    s -= _has(_GOLD, _DOWN, h)
    # Dollar aur Yields Gold ke ulat chalte hain
    s += _has(_USD, _DOWN, h)
    s -= _has(_USD, _UP, h)
    s += _has(_YLD, _DOWN, h)
    s -= _has(_YLD, _UP, h)

    # Policy ke alfaz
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


def sentiment_note(direction):
    if direction == "BULLISH":
        return "Khabrein Gold ke haq mein hain"
    if direction == "SLIGHTLY BULLISH":
        return "Khabrein halki si Gold ke haq mein hain"
    if direction == "BEARISH":
        return "Khabrein Gold ke khilaf hain"
    if direction == "SLIGHTLY BEARISH":
        return "Khabrein halki si Gold ke khilaf hain"
    return "Khabrein mili-juli hain, rukh wazeh nahi"


# ==========================================
# BIAS
# ==========================================

BIAS_NOTES = {
    "BULLISH": "Bullish ka matlab qeemat upar jaye gi",
    "MILD BULLISH": "Mild Bullish ka matlab halki tezi ka rujhan hai",
    "SIDEWAYS": "Sideways ka matlab qeemat ek range mein hai",
    "MILD BEARISH": "Mild Bearish ka matlab halki mandi ka rujhan hai",
    "BEARISH": "Bearish ka matlab qeemat neeche aaye gi",
    "DATA UNAVAILABLE": "Data abhi mojood nahi",
    "INSUFFICIENT DATA": "Data kam hai, Bias nahi nikal saka",
}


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
        reasons.append("Daily close SMA20 se upar hai (+1)")
    else:
        score -= 1
        reasons.append("Daily close SMA20 se neeche hai (-1)")

    if sma20 > sma50:
        score += 1
        reasons.append("Daily SMA20, SMA50 se upar hai (+1)")
    else:
        score -= 1
        reasons.append("Daily SMA20, SMA50 se neeche hai (-1)")

    ema21 = float(h4["Close"].ewm(span=21, adjust=False).mean().iloc[-1])
    if float(h4["Close"].iloc[-1]) > ema21:
        score += 1
        reasons.append("4H close EMA21 se upar hai (+1)")
    else:
        score -= 1
        reasons.append("4H close EMA21 se neeche hai (-1)")

    highs, lows = find_swings(h4, window=2)
    if len(highs) >= 2 and len(lows) >= 2:
        hh = highs[-1] > highs[-2]
        hl = lows[-1] > lows[-2]
        if hh and hl:
            score += 1
            reasons.append("4H structure: Higher Highs aur Higher Lows (+1)")
        elif (not hh) and (not hl):
            score -= 1
            reasons.append("4H structure: Lower Highs aur Lower Lows (-1)")
        else:
            reasons.append("4H structure: mila-jula (0)")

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
# LIQUIDITY, OB, FVG
# ==========================================

def find_order_blocks(df, price, per_side=2):
    """
    OB candidates (sirf woh jo abhi valid hain):
    - Bullish OB: aakhri Bearish candle, phir tez Bullish candle.
    - Bearish OB: aakhri Bullish candle, phir tez Bearish candle.
    Price zone ke aar-paar CLOSE kar jaye to zone hata diya jata hai.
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

        # Tez candle normal volatility ke muqable mazboot honi chahiye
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
    """Unfilled FVG (3 candle ka gap), chhote gaps nazarandaz."""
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
                continue  # poora fill ho chuka
            partial = bool(later_l.size and (later_l < high).any())
            found.append(
                {"type": "BULLISH", "low": low, "high": high,
                 "time": df.index[i - 1], "tested": partial, "kind": "FVG"}
            )

        # Bearish FVG
        elif l[i - 2] - h[i] >= min_gap:
            low, high = float(h[i]), float(l[i - 2])
            if later_h.size and (later_h >= high).any():
                continue  # poora fill ho chuka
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
    """Sab kuch aik baar cache shuda data se nikalein."""
    h1 = get_data("1h", "30d")

    if h1 is None or len(h1) < 60:
        return None

    # Agar data Futures (GC=F) ka ho to har candle ko Spot ke mutabiq shift karein.
    # Is se saare levels broker ke XAUUSD se milte hain.
    basis = 0.0
    spot = get_spot()
    futures_close = float(h1["Close"].iloc[-1])
    source = last_source()
    adjusted = False

    if spot and source == "GC=F":
        gap = futures_close - spot["price"]
        if abs(gap) <= MAX_BASIS:
            h1 = h1 - gap  # copy banti hai, cache ka asal data nahi badalta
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


# ==========================================
# TEXT FORMATTING (chhoti lines)
# ==========================================

def zone_name(z):
    return f"{z['type'].title()} {z['kind']}"  # jaise "Bullish OB"


def fmt_levels(levels):
    if not levels:
        return "  Koi level nahi mila"
    lines = []
    for c in levels:
        extra = f" (Equal level x{c['n']})" if c["n"] > 1 else ""
        lines.append(f"  • {c['price']:.2f}{extra}")
    return "\n".join(lines)


def fmt_zones(zones, empty):
    if not zones:
        return f"  {empty}"
    blocks = []
    for z in zones:
        status = "Tested" if z["tested"] else "Fresh"
        blocks.append(
            f"  • {zone_name(z)}: {z['low']:.2f} - {z['high']:.2f}\n"
            f"    Time: {fmt_time(z['time'])} PKT\n"
            f"    Status: {status}"
        )
    return "\n".join(blocks)


def price_tag(ctx):
    if ctx.get("adjusted"):
        return " (Spot-adjusted)"
    if ctx.get("source") == "GC=F":
        return " (FUTURES, adjust nahi)"
    return ""


def price_block(ctx):
    spot = ctx.get("spot")
    lines = []

    if ctx.get("adjusted"):
        lines.append(f"💰 Gold (Spot): {ctx['price']:.2f}")
        lines.append("Data Futures (GC=F) se aaya hai")
        lines.append(f"Levels {-ctx['basis']:+.2f} shift karke Spot ke mutabiq kiye")
    elif ctx.get("source") == "GC=F":
        lines.append(f"💰 Gold (FUTURES GC=F): {ctx['price']:.2f}")
        lines.append("⚠️ Spot feed abhi available nahi")
        lines.append("Futures aam tor par Spot se upar hoti hai")
        lines.append("Levels adjust NAHI huay")
    else:
        lines.append(f"💰 Gold (Spot): {ctx['price']:.2f}  ({ctx['source']})")

    if spot:
        if not ctx.get("adjusted"):
            lines.append(f"📡 Live Spot: {spot['price']:.2f}")
        if spot.get("stale"):
            lines.append("⚠️ Spot feed purani lag rahi hai")

    return "\n".join(lines) + "\n"


def liquidity_text(ctx):
    return (
        "Buy-side Liquidity (Price ke upar):\n" + fmt_levels(ctx["upper"])
        + "\n\nSell-side Liquidity (Price ke neeche):\n" + fmt_levels(ctx["lower"])
    )


# ==========================================
# ENTRY PLAN
# ==========================================

def compute_plan(ctx, bias):
    """Entry, Stop Loss aur Target ka shart wala plan (dict)."""
    price, a = ctx["price"], ctx["atr"]
    side = bias_dir(bias)

    if side == 0:
        return {"ok": False, "why": "no_bias", "bias": bias}

    wanted = "BULLISH" if side > 0 else "BEARISH"
    cands = [z for z in (ctx["obs"] + ctx["fvgs"]) if z["type"] == wanted]

    if not cands:
        return {"ok": False, "why": "no_zone", "bias": bias}

    z = min(cands, key=lambda z: abs(price - (z["low"] + z["high"]) / 2))
    entry = (z["low"] + z["high"]) / 2

    if side > 0:
        stop = z["low"] - 0.5 * a
        risk = entry - stop
        levels = [c["price"] for c in ctx["upper"] if c["price"] > entry][:2]
        name = "BUY"
    else:
        stop = z["high"] + 0.5 * a
        risk = stop - entry
        levels = [c["price"] for c in ctx["lower"] if c["price"] < entry][:2]
        name = "SELL"

    if risk <= 0:
        return {"ok": False, "why": "thin", "bias": bias}

    targets = [(t, (t - entry) * side / risk) for t in levels]
    ref = False

    if not targets:
        targets = [(entry + side * 2 * risk, 2.0)]
        ref = True

    return {
        "ok": True,
        "name": name,
        "direction": side,
        "zone": z,
        "entry": entry,
        "stop": stop,
        "risk": risk,
        "targets": targets,
        "ref_target": ref,
    }


def plan_text(plan):
    if not plan["ok"]:
        if plan["why"] == "no_bias":
            return (
                "Bias wazeh nahi hai\n"
                "Intezar karein (WAIT)\n"
                "Is halat mein Entry plan nahi banta"
            )
        if plan["why"] == "no_zone":
            return (
                f"Bias {plan['bias']} hai\n"
                "Lekin qareeb koi valid zone nahi\n"
                "Pullback ka intezar karein (WAIT)"
            )
        return (
            "Zone bohat chhota hai\n"
            "Is liye plan nahi banaya\n"
            "Intezar karein (WAIT)"
        )

    z = plan["zone"]
    lines = [
        f"{plan['name']} scenario (SIGNAL NAHI)",
        "Ye sirf shart wala plan hai",
        "",
        f"Zone: {z['low']:.2f} - {z['high']:.2f} ({z['kind']})",
        f"Entry: {plan['entry']:.2f}",
        "Entry zone ke beech mein hai",
        f"Stop Loss: {plan['stop']:.2f}",
        "Stop Loss zone ke bahar + 0.5 ATR par hai",
        f"Risk: {plan['risk']:.2f} point",
    ]

    for i, (t, rr) in enumerate(plan["targets"], 1):
        if plan["ref_target"]:
            lines.append(f"Target (2R): {t:.2f}")
            lines.append("Koi Liquidity level nahi mila, isliye 2R liya")
        else:
            lines.append(f"Target {i}: {t:.2f} (R:R 1:{rr:.1f})")

    if not plan["ref_target"]:
        lines.append("R:R ka matlab Risk ke muqable Reward")
        if plan["targets"][0][1] < 1.5:
            lines.append("⚠️ Pehle Target ka R:R 1.5 se kam hai")
            lines.append("Ye kamzor setup ho sakta hai")

    lines += [
        "",
        "Kaise istemal karein:",
        "1) Price zone tak aaye tab hi dekhein",
        "2) 5m ya 15m chart par confirmation dekhein",
        f"3) H1 candle {plan['stop']:.2f} ke bahar close ho to plan khatam",
        "4) Itna Risk lein jitna bardasht kar saken",
    ]
    return "\n".join(lines)


# ==========================================
# REPORTS (har command ke liye)
# ==========================================

NO_DATA = (
    "Market ka data abhi mojood nahi\n"
    "Aik minute baad dobara koshish karein"
)

DISCLAIMER = (
    "⚠️ Sirf taleemi tajzia hai\n"
    "⚠️ Ye trading mashwara nahi\n"
    "⚠️ Zones sirf candidates hain\n"
    "⚠️ News Sentiment sirf keywords par hai\n"
    "⚠️ Chart par khud tasdeeq karein\n"
    "⚠️ Data late ya adhoora ho sakta hai"
)


def report_start():
    return (
        "🥇 GOLD ANALYSIS BOT V3.2\n\n"
        "Commands:\n"
        "/final - Poori report + Chart\n"
        "/chart - OB aur FVG ka Chart\n"
        "/entry - Entry, Stop Loss, Target plan\n"
        "/bias - Market Bias\n"
        "/liquidity - Liquidity levels\n"
        "/ob - OB zones\n"
        "/fvg - FVG zones\n"
        "/news - News aur Sentiment\n"
        "/price - Live Price check\n\n"
        "Sirf taleemi tajzia hai\n"
        "Trading mashwara nahi"
    )


def report_price():
    ctx = gather()
    spot = get_spot()

    if ctx is None and spot is None:
        return NO_DATA

    lines = ["💰 PRICE CHECK", ""]

    if spot:
        tag = " [PURANI]" if spot.get("stale") else ""
        lines.append(f"Live Spot (XAU/USD): {spot['price']:.2f}{tag}")
    else:
        lines.append("Live Spot feed abhi available nahi")

    if ctx:
        raw = ctx["price"] + ctx["basis"]  # Yahoo ki asal aakhri Price
        lines.append(f"Yahoo {ctx['source']}: {raw:.2f}")
        if spot:
            lines.append(f"Farq (Yahoo - Spot): {raw - spot['price']:+.2f}")
        lines.append(f"Aakhri H1 candle: {fmt_time(ctx['h1'].index[-1])} PKT")

        note = stale_note(ctx["h1"])
        if note:
            lines.append("")
            lines.append(note)

    lines += [
        "",
        "Futures aam tor par Spot se 10-25 point upar hoti hai",
        "Broker ki Price mein 0.3-1.5 point ka farq normal hai",
    ]
    return "\n".join(lines)


def report_news():
    direction, scored = news_analysis()

    if not scored:
        return "News abhi available nahi"

    icon = {1: "🟢", -1: "🔴", 0: "⚪"}
    msg = (
        "📰 NEWS REPORT\n\n"
        f"Sentiment: {direction}\n"
        f"{sentiment_note(direction)}\n\n"
    )

    for i, (h, s) in enumerate(scored, 1):
        msg += f"{i}. {icon[s]} {h}\n\n"

    msg += (
        "🟢 = Gold ke liye Bullish\n"
        "🔴 = Gold ke liye Bearish\n"
        "⚪ = Rukh wazeh nahi"
    )
    return msg


def report_bias():
    label, reasons = compute_bias()
    msg = f"📊 MARKET BIAS\n\n{label}\n{BIAS_NOTES.get(label, '')}\n"
    if reasons:
        msg += "\nWajah:\n" + "\n".join(f"  • {r}" for r in reasons)
    return msg


def report_liquidity():
    ctx = gather()
    if ctx is None:
        return NO_DATA
    return (
        f"💧 LIQUIDITY REPORT\n\nPrice: {ctx['price']:.2f}{price_tag(ctx)}\n\n"
        f"{liquidity_text(ctx)}\n\n"
        "Liquidity woh levels hain jahan Stop Loss orders hote hain\n"
        "Price aksar in levels tak jati hai"
    )


def report_ob():
    ctx = gather()
    if ctx is None:
        return NO_DATA
    return (
        f"🧱 OB REPORT\n\nPrice: {ctx['price']:.2f}{price_tag(ctx)}\n\n"
        + fmt_zones(ctx["obs"], "Qareeb koi valid OB nahi")
        + "\n\nOB ka matlab Order Block hai"
        "\nFresh = zone abhi touch nahi hua"
        "\nTested = Price zone ko touch kar chuki hai"
        "\nSirf valid OB dikhaye hain"
    )


def report_fvg():
    ctx = gather()
    if ctx is None:
        return NO_DATA
    return (
        f"⚡ FVG REPORT\n\nPrice: {ctx['price']:.2f}{price_tag(ctx)}\n\n"
        + fmt_zones(ctx["fvgs"], "Qareeb koi unfilled FVG nahi")
        + "\n\nFVG ka matlab Fair Value Gap hai"
        "\nYe Price mein khali jagah (gap) hai"
        "\nFresh = gap abhi bhara nahi"
        "\nTested = gap kuch bhar chuka hai"
        "\nSirf unfilled FVG dikhaye hain"
    )


def report_entry():
    ctx = gather()
    if ctx is None:
        return NO_DATA

    bias, _ = compute_bias()
    plan = compute_plan(ctx, bias)

    return (
        "🎯 ENTRY PLAN\n\n"
        f"Price: {ctx['price']:.2f}{price_tag(ctx)}\n"
        f"ATR (1H): {ctx['atr']:.2f}\n"
        "ATR ka matlab ek candle ki ausat hilqat\n"
        f"Bias: {bias}\n"
        f"{BIAS_NOTES.get(bias, '')}\n\n"
        "OB:\n" + fmt_zones(ctx["obs"], "Qareeb koi nahi") + "\n\n"
        "FVG:\n" + fmt_zones(ctx["fvgs"], "Qareeb koi nahi") + "\n\n"
        "Liquidity:\n" + liquidity_text(ctx) + "\n\n"
        "━━━━━━━━━━━━━━━━━━\n"
        + plan_text(plan) + "\n\n"
        + DISCLAIMER
    )


def final_text(ctx, bias, news_dir, plan):
    b, n = bias_dir(bias), 0
    if "BULLISH" in news_dir:
        n = 1
    elif "BEARISH" in news_dir:
        n = -1

    if b != 0 and n != 0 and b == n:
        alignment = "ALIGNED\nBias aur News ek taraf hain"
    elif b != 0 and n != 0 and b != n:
        alignment = "CONFLICT\nBias aur News alag taraf hain\nConfidence kam hai"
    else:
        alignment = "UNCLEAR\nDono mein se aik ka rukh wazeh nahi"

    msg = (
        "👑 FINAL REPORT\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        + price_block(ctx)
        + f"🕒 Aakhri candle: {fmt_time(ctx['h1'].index[-1])} PKT\n"
    )

    note = stale_note(ctx["h1"])
    if note:
        msg += note + "\n"

    msg += (
        f"\n📰 News: {news_dir}\n"
        f"{sentiment_note(news_dir)}\n\n"
        f"📊 Bias: {bias}\n"
        f"{BIAS_NOTES.get(bias, '')}\n\n"
        f"🤝 Alignment: {alignment}\n\n"
        "💧 Liquidity:\n" + liquidity_text(ctx) + "\n\n"
        "🧱 OB:\n" + fmt_zones(ctx["obs"], "Qareeb koi nahi") + "\n\n"
        "⚡ FVG:\n" + fmt_zones(ctx["fvgs"], "Qareeb koi nahi") + "\n\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "🎯 Entry Plan:\n" + plan_text(plan) + "\n\n"
        + DISCLAIMER
    )
    return msg


# ==========================================
# CHART 1: /chart (OB aur FVG ke dabbay)
# ==========================================

CHART_GREEN = "#16a34a"  # Bullish zone
CHART_RED = "#dc2626"    # Bearish zone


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
    Green = Bullish zone, Red = Bearish zone.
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

    # ---- maujooda Price ----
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
        "Solid line wala box OB hai\nDashed line wala box FVG hai\n"
        "Sirf taleemi tajzia hai, trading mashwara nahi",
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
        caption += "\n\nAbhi Price ke qareeb koi zone nahi mila"
    if hidden:
        caption += f"\n{hidden} zone chart ki range se bahar hain"
    if ctx["source"] == "GC=F" and not ctx["adjusted"]:
        caption += "\n\n⚠️ Price Futures ki hai, Spot nahi"
        caption += "\nLevels mein farq ho sakta hai"

    caption += "\n\n⚠️ Sirf taleemi tajzia hai"
    caption += "\nTrading mashwara nahi"

    return buf.getvalue(), caption


# ==========================================
# CHART 2: /final (Entry, Stop Loss, Target ke saath)
# ==========================================

F_BG = "#0b1220"
F_PANEL = "#0f172a"
F_GRID = "#1e293b"
F_TEXT = "#e2e8f0"
F_ZONE_GREEN = "#22c55e"   # Bullish zone
F_ZONE_RED = "#ef4444"     # Bearish zone
F_ENTRY = "#00c853"        # Entry = green line
F_STOP = "#ff1744"         # Stop Loss = red line
F_TARGET = "#2979ff"       # Target = blue line
F_LIQ = "#f59e0b"          # Liquidity = amber dotted line


def build_final_chart(ctx, plan, bars=110):
    """
    Dark chart: OB, FVG, Liquidity, Entry (green), Stop Loss (red), Target (blue).
    Returns (png_bytes, caption).
    """
    df = ctx["h1"].tail(bars)
    n = len(df)

    o = df["Open"].to_numpy()
    h = df["High"].to_numpy()
    l = df["Low"].to_numpy()
    c = df["Close"].to_numpy()
    x = np.arange(n)
    price = ctx["price"]

    fig = Figure(figsize=(14, 8.5), dpi=150, facecolor=F_BG)
    ax = fig.add_subplot(111)
    ax.set_facecolor(F_PANEL)
    ax.tick_params(colors=F_TEXT, labelsize=8)
    for spine in ax.spines.values():
        spine.set_color("#334155")
    ax.grid(True, color=F_GRID, linewidth=0.8)

    # ---- visible range (plan ke levels bhi shamil) ----
    y_lo, y_hi = float(l.min()), float(h.max())
    if plan["ok"]:
        vals = [plan["entry"], plan["stop"]] + [t for t, _ in plan["targets"]]
        y_lo, y_hi = min(y_lo, min(vals)), max(y_hi, max(vals))
    pad = (y_hi - y_lo) * 0.08
    view_lo, view_hi = y_lo - pad, y_hi + pad

    right_margin = 46
    tag_x = n + 24  # Entry / Stop Loss / Target ke tags yahan

    # ---- Liquidity lines ----
    for name, levels in (("Buy-side", ctx["upper"]), ("Sell-side", ctx["lower"])):
        for lv in levels:
            p = lv["price"]
            if p < view_lo or p > view_hi:
                continue
            ax.axhline(p, color=F_LIQ, linestyle=":", linewidth=1.2, zorder=2)
            ax.text(
                0.5, p, f" {name} Liquidity {p:.1f} ",
                color=F_LIQ, fontsize=7.5, va="bottom", ha="left",
                bbox=dict(facecolor=F_PANEL, edgecolor="none", alpha=0.85, pad=1),
                zorder=6,
            )

    # ---- OB / FVG boxes ----
    hidden = 0
    for z in ctx["obs"] + ctx["fvgs"]:
        if z["high"] < view_lo or z["low"] > view_hi:
            hidden += 1
            continue

        color = F_ZONE_GREEN if z["type"] == "BULLISH" else F_ZONE_RED
        is_plan_zone = plan["ok"] and z is plan["zone"]

        x0 = int(df.index.searchsorted(z["time"]))
        x0 = max(0, min(x0, n - 1))
        x_end = n - 0.5 + right_margin

        ax.add_patch(
            Rectangle(
                (x0 - 0.5, z["low"]),
                x_end - (x0 - 0.5),
                z["high"] - z["low"],
                facecolor=color,
                alpha=0.25,
                edgecolor="white" if is_plan_zone else color,
                linewidth=2.4 if is_plan_zone else 1.2,
                linestyle="-" if z["kind"] == "OB" else "--",
                zorder=1,
            )
        )
        ax.text(
            n + 0.5,
            (z["low"] + z["high"]) / 2,
            f" {zone_name(z)}  {z['low']:.1f}-{z['high']:.1f} ",
            color=color,
            fontsize=8,
            fontweight="bold",
            va="center",
            ha="left",
            bbox=dict(facecolor=F_PANEL, edgecolor="none", alpha=0.9, pad=1.2),
            zorder=8,  # Entry / Stop Loss ki lakeeron ke upar
        )

    # ---- candles ----
    up = c >= o
    ax.vlines(x, l, h, color="#94a3b8", linewidth=0.8, zorder=3)
    body_h = np.maximum(np.abs(c - o), (y_hi - y_lo) * 0.0015)
    ax.bar(
        x,
        body_h,
        bottom=np.minimum(o, c),
        width=0.65,
        color=np.where(up, "#e2e8f0", "#475569"),
        edgecolor="#94a3b8",
        linewidth=0.6,
        zorder=4,
    )

    # ---- maujooda Price (label title mein) ----
    ax.axhline(price, color="white", linestyle=":", linewidth=0.9, alpha=0.8, zorder=3)

    # ---- Entry / Stop Loss / Target ----
    if plan["ok"]:
        tags = [
            (plan["entry"], F_ENTRY, f"ENTRY {plan['entry']:.2f}", "black"),
            (plan["stop"], F_STOP, f"STOP LOSS {plan['stop']:.2f}", "white"),
        ]
        for i, (t, _rr) in enumerate(plan["targets"], 1):
            label = "TARGET (2R)" if plan["ref_target"] else f"TARGET {i}"
            tags.append((t, F_TARGET, f"{label} {t:.2f}", "white"))

        # Lakeerein sahi jagah par, tags aapas mein na takrayen
        min_gap = (view_hi - view_lo) * 0.035
        tags.sort(key=lambda tg: tg[0])
        placed = []
        for p, color, text, txt_color in tags:
            ax.axhline(p, color=color, linewidth=2.0, zorder=7)
            ty = p if not placed else max(p, placed[-1] + min_gap)
            placed.append(ty)
            ax.text(
                tag_x, ty, f" {text} ",
                color=txt_color, fontsize=9, fontweight="bold",
                va="center", ha="left",
                bbox=dict(facecolor=color, edgecolor="none", pad=2.5),
                zorder=9,
            )
    else:
        ax.text(
            0.5, 0.97,
            "Abhi Entry setup nahi hai\nIntezar karein (WAIT)",
            transform=ax.transAxes, ha="center", va="top",
            color=F_TEXT, fontsize=12, fontweight="bold",
            bbox=dict(facecolor="#1e293b", edgecolor="#475569", pad=7),
            zorder=10,
        )

    # ---- axis, title ----
    ax.set_xlim(-1, n + right_margin)
    ax.set_ylim(view_lo, view_hi)

    ticks = np.unique(np.linspace(0, n - 1, 8).astype(int))
    ax.set_xticks(ticks)
    ax.set_xticklabels([_axis_time(df.index[i]) for i in ticks], fontsize=8, color=F_TEXT)

    ax.set_title(
        f"Gold (XAUUSD) - H1 Final Chart   |   Price {price:.2f}",
        fontsize=13, fontweight="bold", color=F_TEXT,
    )
    ax.set_xlabel("Time (Pakistan)", color=F_TEXT)
    ax.set_ylabel("Price (USD)", color=F_TEXT)

    # ---- legend (neeche) ----
    handles = [
        Patch(facecolor=F_ZONE_GREEN, edgecolor=F_ZONE_GREEN, alpha=0.5,
              label="Bullish zone (hara box)"),
        Patch(facecolor=F_ZONE_RED, edgecolor=F_ZONE_RED, alpha=0.5,
              label="Bearish zone (lal box)"),
        Line2D([0], [0], color=F_LIQ, linestyle=":", linewidth=1.6,
               label="Liquidity (dotted line)"),
    ]
    if plan["ok"]:
        handles += [
            Line2D([0], [0], color=F_ENTRY, linewidth=2.5, label="Entry (green line)"),
            Line2D([0], [0], color=F_STOP, linewidth=2.5, label="Stop Loss (red line)"),
            Line2D([0], [0], color=F_TARGET, linewidth=2.5, label="Target (blue line)"),
        ]

    fig.subplots_adjust(bottom=0.2)

    fig.legend(
        handles=handles,
        loc="lower center",
        bbox_to_anchor=(0.5, 0.065),
        ncol=3,
        fontsize=9,
        facecolor=F_PANEL,
        edgecolor="#334155",
        labelcolor=F_TEXT,
    )

    foot = []
    if plan["ok"]:
        foot.append("Moti safed border wala box Entry zone hai")
    foot.append("Solid line wala box OB hai, Dashed line wala box FVG hai")
    foot.append("Sirf taleemi tajzia hai, trading mashwara nahi")
    fig.text(0.5, 0.01, "\n".join(foot), ha="center", fontsize=8, color="#94a3b8")

    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight", facecolor=fig.get_facecolor())

    # ---- caption (chhoti lines) ----
    caption = (
        "📊 Gold (XAUUSD) - Final Chart\n"
        f"Price: {price:.2f}\n\n"
    )
    if plan["ok"]:
        caption += (
            f"{plan['name']} scenario\n\n"
            "🟩 Green line = Entry\n"
            "🟥 Red line = Stop Loss\n"
            "🟦 Blue line = Target\n\n"
        )
    else:
        caption += "Abhi Entry setup nahi hai\nIntezar karein (WAIT)\n\n"

    caption += (
        "OB aur FVG boxes mein hain\n"
        "Liquidity dotted lines hain\n"
        "Time Pakistan ka hai"
    )
    if hidden:
        caption += f"\n{hidden} zone chart ki range se bahar hain"

    caption += "\n\nPoori report neeche hai"
    return buf.getvalue(), caption


def run_final():
    """Final report ke liye sab kuch aik saath. Returns (png, caption, text) ya None."""
    ctx = gather()
    if ctx is None:
        return None

    bias, _reasons = compute_bias()
    news_dir, _scored = news_analysis()
    plan = compute_plan(ctx, bias)

    try:
        png, caption = build_final_chart(ctx, plan)
    except Exception:
        log.exception("Final chart error")
        png, caption = None, None

    return png, caption, final_text(ctx, bias, news_dir, plan)


# ==========================================
# TELEGRAM
# ==========================================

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


GENERIC_ERROR = (
    "⚠️ Kuch masla aaya\n"
    "Thori dair baad dobara koshish karein"
)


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
            # Bhari kaam alag thread mein, taake bot atke nahi
            text = await asyncio.to_thread(func)
        except Exception:
            log.exception("Handler error in %s", func.__name__)
            text = GENERIC_ERROR

        for part in split_text(text):
            await msg.reply_text(part)

    return handler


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
        await msg.reply_text(NO_DATA)
        return

    png, caption = result
    await msg.reply_photo(photo=png, caption=caption)


async def final_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if msg is None:
        return

    try:
        await msg.chat.send_action(ChatAction.UPLOAD_PHOTO)
    except Exception:
        pass

    try:
        result = await asyncio.to_thread(run_final)
    except Exception:
        log.exception("Final error")
        await msg.reply_text(GENERIC_ERROR)
        return

    if result is None:
        await msg.reply_text(NO_DATA)
        return

    png, caption, text = result

    if png:
        try:
            await msg.reply_photo(photo=png, caption=caption)
        except Exception:
            log.exception("Final photo send failed")

    for part in split_text(text):
        await msg.reply_text(part)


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
}


def main():
    token = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")

    if not token:
        raise ValueError("BOT_TOKEN environment variable missing.")

    app = ApplicationBuilder().token(token).build()

    for name, func in COMMANDS.items():
        app.add_handler(CommandHandler(name, make_handler(func)))

    app.add_handler(CommandHandler("chart", chart_handler))
    app.add_handler(CommandHandler("final", final_handler))

    app.add_error_handler(on_error)

    log.info("Gold Analysis Bot V3.2 started!")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
