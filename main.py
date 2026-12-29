"""
GOLD ANALYSIS BOT V6.2
Educational XAUUSD analysis bot.
Candles: XAUS chart API (COMEX futures) shifted to spot price.
Live price: XAUS spot API (updates every 30 seconds).
Liquidity levels are technical proxies, not real orders.
"""
import asyncio
import io
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import numpy as np
import pandas as pd
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle
from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes

# ---------------- SETTINGS ----------------
SYMBOL = "xau"
INTERVAL = "1h"
PERIOD = "3mo"
DATA_URL = "https://xaus.com/api/v1/chart"
SPOT_URL = "https://xaus.com/api/v1/spot"
TIMEZONE = "Asia/Karachi"
CACHE_SECONDS = 90
TELEGRAM_LIMIT = 3900
MIN_RR = 1.5
MAX_ZONE_ATR = 2.0
CHART_ZONE_ATR = 2.2

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("goldbot")

_cache = {"time": 0.0, "df": None}
_cache_lock = threading.Lock()
_chart_semaphore = asyncio.Semaphore(1)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; GoldAnalysisBot/6.2)",
    "Accept": "application/json",
}

# ---------------- DATA ----------------
def _cached():
    return _cache["df"].copy() if _cache["df"] is not None else None

def _get_json(url):
    request = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))

def download_data(force=False):
    now = time.time()
    with _cache_lock:
        if not force and _cache["df"] is not None and now - _cache["time"] < CACHE_SECONDS:
            return _cache["df"].copy()

    params = urllib.parse.urlencode(
        {"symbol": SYMBOL, "range": PERIOD, "interval": INTERVAL}
    )
    try:
        payload = _get_json(f"{DATA_URL}?{params}")
        if not isinstance(payload, dict):
            log.error("XAUS returned an unexpected response type")
            return _cached()
        if payload.get("interval") not in (None, "1h"):
            log.error("XAUS returned unexpected interval: %s", payload.get("interval"))
            return _cached()
        data_state = payload.get("data_state") or {}
        if data_state.get("status") == "unavailable":
            log.error("XAUS data unavailable: %s", data_state)
            return _cached()

        points = payload.get("points") or []
        if not points:
            log.error("XAUS returned no candles")
            return _cached()

        df = pd.DataFrame(points)
        if not all(c in df.columns for c in ["t", "o", "h", "l", "c"]):
            log.error("XAUS response missing OHLC fields: %s", list(df.columns))
            return _cached()

        df["Date"] = pd.to_datetime(
            pd.to_numeric(df["t"], errors="coerce"),
            unit="s", utc=True, errors="coerce",
        )
        df = df.rename(columns={"o": "Open", "h": "High", "l": "Low", "c": "Close"})
        df = df.set_index("Date")
        for col in ("Open", "High", "Low", "Close"):
            df[col] = pd.to_numeric(df[col], errors="coerce")
        df = df[["Open", "High", "Low", "Close"]].dropna()
        df = df[~df.index.duplicated(keep="last")].sort_index()

        if len(df) < 80:
            log.warning("XAUS returned too few candles: %s", len(df))
            return _cached()

        with _cache_lock:
            _cache.update(time=now, df=df.copy())
        log.info("Loaded %s XAU H1 candles", len(df))
        return df

    except urllib.error.HTTPError as exc:
        log.error("XAUS HTTP error %s: %s", exc.code, exc.reason)
    except urllib.error.URLError as exc:
        log.error("XAUS connection error: %s", exc.reason)
    except Exception:
        log.exception("XAUS download failed")
    return _cached()

def _find_price(obj):
    """Spot response mein price wali field dhoondo, chahe andar chhupi ho."""
    if isinstance(obj, dict):
        for key in ("price", "spot", "xau_usd", "xauusd", "usd", "value", "rate"):
            val = obj.get(key)
            if isinstance(val, (int, float)) and 500 < val < 20000:
                return float(val)
        for val in obj.values():
            found = _find_price(val)
            if found:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _find_price(item)
            if found:
                return found
    return None

def fetch_spot_price():
    """Asli spot qeemat, jo TradingView par dikhti hai."""
    try:
        payload = _get_json(SPOT_URL)
        price = _find_price(payload)
        if price:
            return price
        log.warning("Spot response mein price nahi mili: %s", str(payload)[:300])
    except Exception:
        log.exception("Spot price download failed")
    return None

def shift_to_spot(df):
    """Futures candles ko spot qeemat par le aao taake levels TradingView se milein."""
    spot = fetch_spot_price()
    if not spot:
        log.warning("Spot nahi mili, futures qeemat hi use hogi")
        return df, None
    shift = spot - float(df["Close"].iloc[-1])
    if abs(shift) >= 100:
        log.warning("Spot shift ajeeb hai (%.2f), ignore kar raha hun", shift)
        return df, None
    df = df.copy()
    for col in ("Open", "High", "Low", "Close"):
        df[col] = df[col] + shift
    log.info("Spot shift applied: %+.2f (spot %.2f)", shift, spot)
    return df, spot

def time_text(ts):
    try:
        if ts.tzinfo is None:
            ts = ts.tz_localize("UTC")
        return ts.tz_convert(TIMEZONE).strftime("%d %b %Y, %H:%M PKT")
    except Exception:
        return str(ts)

def data_age_note(df):
    try:
        last = df.index[-1]
        now = pd.Timestamp.now(tz="UTC")
        age_hours = (now - last).total_seconds() / 3600
        if age_hours <= 4:
            return ""
        if now.dayofweek >= 5:
            return "ℹ️ Weekend/chhutti hai, gold market band hai. Ye aakhri available data hai."
        return f"⚠️ Data warning: aakhri candle taqreeban {age_hours:.1f} ghantay purani hai."
    except Exception:
        return ""

# ---------------- INDICATORS ----------------
def add_indicators(df):
    d = df.copy()
    close = d["Close"]
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    d["RSI"] = 100 - (100 / (1 + rs))

    prev = close.shift(1)
    tr = pd.concat(
        [d["High"] - d["Low"], (d["High"] - prev).abs(), (d["Low"] - prev).abs()],
        axis=1,
    ).max(axis=1)
    d["ATR"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    d["EMA20"] = close.ewm(span=20, adjust=False).mean()
    d["EMA50"] = close.ewm(span=50, adjust=False).mean()
    d["EMA200"] = close.ewm(span=200, adjust=False).mean()
    return d

def pivot_points(df, left=3, right=3):
    highs, lows = [], []
    h, l = df["High"].to_numpy(), df["Low"].to_numpy()
    for i in range(left, len(df) - right):
        if h[i] == np.max(h[i - left:i + right + 1]):
            if not highs or highs[-1][1] != float(h[i]):
                highs.append((i, float(h[i])))
        if l[i] == np.min(l[i - left:i + right + 1]):
            if not lows or lows[-1][1] != float(l[i]):
                lows.append((i, float(l[i])))
    return highs, lows

def cluster_prices(values, tolerance):
    clusters = []
    for value in sorted(values):
        if clusters and abs(value - clusters[-1]["price"]) <= tolerance:
            c = clusters[-1]
            c["values"].append(value)
            c["price"] = float(np.mean(c["values"]))
        else:
            clusters.append({"price": value, "values": [value]})
    return [{"price": x["price"], "touches": len(x["values"])} for x in clusters]

def strength_text(touches):
    if touches >= 3:
        return "mazboot"
    if touches == 2:
        return "darmiyana"
    return "kamzor"

def detect_structure(df):
    tail = df.tail(180)
    highs, lows = pivot_points(tail, 3, 3)
    result = {"highs": highs, "lows": lows, "bos": None, "choch": None, "trend": "RANGE"}
    if len(highs) < 2 or len(lows) < 2:
        return result

    hh = highs[-1][1] > highs[-2][1]
    hl = lows[-1][1] > lows[-2][1]
    lh = highs[-1][1] < highs[-2][1]
    ll = lows[-1][1] < lows[-2][1]
    if hh and hl:
        result["trend"] = "BULLISH"
    elif lh and ll:
        result["trend"] = "BEARISH"

    closes = tail["Close"].to_numpy()
    last_high, last_low = highs[-1][1], lows[-1][1]
    recent = closes[-7:]
    if closes[-1] > last_high and np.any(recent[:-1] <= last_high):
        result["bos"] = ("Bullish BOS", last_high)
        if result["trend"] == "BEARISH":
            result["choch"] = ("Bullish CHoCH", last_high)
    elif closes[-1] < last_low and np.any(recent[:-1] >= last_low):
        result["bos"] = ("Bearish BOS", last_low)
        if result["trend"] == "BULLISH":
            result["choch"] = ("Bearish CHoCH", last_low)
    return result

def detect_zones(df, max_zones=6):
    d = df.tail(180).reset_index()
    atr_series = d["ATR"].to_numpy()
    zones = []

    for i in range(2, len(d)):
        av = atr_series[i]
        if not np.isfinite(av) or av <= 0:
            continue
        if float(d.loc[i, "Low"]) - float(d.loc[i - 2, "High"]) > 0.18 * av:
            lo, hi = float(d.loc[i - 2, "High"]), float(d.loc[i, "Low"])
            later = d.loc[i + 1:]
            if later.empty or not (later["Low"] <= lo).any():
                zones.append({"kind": "FVG", "side": "BULLISH", "low": lo, "high": hi, "index": i})
        if float(d.loc[i - 2, "Low"]) - float(d.loc[i, "High"]) > 0.18 * av:
            lo, hi = float(d.loc[i, "High"]), float(d.loc[i - 2, "Low"])
            later = d.loc[i + 1:]
            if later.empty or not (later["High"] >= hi).any():
                zones.append({"kind": "FVG", "side": "BEARISH", "low": lo, "high": hi, "index": i})

    for i in range(15, len(d) - 1):
        av = atr_series[i]
        if not np.isfinite(av) or av <= 0:
            continue
        o, c = float(d.loc[i, "Open"]), float(d.loc[i, "Close"])
        no, nc = float(d.loc[i + 1, "Open"]), float(d.loc[i + 1, "Close"])
        if c < o and nc > no and (nc - no) > av and nc > float(d.loc[i, "High"]):
            lo, hi = float(d.loc[i, "Low"]), o
            if not (d.loc[i + 2:, "Close"] < lo).any():
                zones.append({"kind": "OB", "side": "BULLISH", "low": lo, "high": hi, "index": i})
        elif c > o and nc < no and (no - nc) > av and nc < float(d.loc[i, "Low"]):
            lo, hi = o, float(d.loc[i, "High"])
            if not (d.loc[i + 2:, "Close"] > hi).any():
                zones.append({"kind": "OB", "side": "BEARISH", "low": lo, "high": hi, "index": i})

    price = float(df["Close"].iloc[-1])
    valid = [z for z in zones
             if (z["side"] == "BULLISH" and z["low"] < price)
             or (z["side"] == "BEARISH" and z["high"] > price)]
    valid.sort(key=lambda z: abs(price - (z["low"] + z["high"]) / 2))

    picked = []
    for z in valid:
        overlap = any(
            z["side"] == p["side"] and z["kind"] == p["kind"]
            and z["low"] <= p["high"] and p["low"] <= z["high"]
            for p in picked
        )
        if not overlap:
            picked.append(z)
        if len(picked) >= max_zones:
            break
    return picked

def analyse_market(df, spot=None):
    d = add_indicators(df)
    price = float(d["Close"].iloc[-1])
    atr_v = float(d["ATR"].iloc[-1]) if pd.notna(d["ATR"].iloc[-1]) else price * 0.002
    rsi = float(d["RSI"].iloc[-1]) if pd.notna(d["RSI"].iloc[-1]) else 50.0
    structure = detect_structure(d)

    score, reasons = 0, []
    checks = [
        (price > float(d["EMA20"].iloc[-1]), "Price EMA20 se upar", "Price EMA20 se neeche"),
        (float(d["EMA20"].iloc[-1]) > float(d["EMA50"].iloc[-1]),
         "EMA20, EMA50 se upar", "EMA20, EMA50 se neeche"),
        (price > float(d["EMA200"].iloc[-1]), "Price EMA200 se upar", "Price EMA200 se neeche"),
    ]
    for ok, up_text, down_text in checks:
        score += 1 if ok else -1
        reasons.append(up_text if ok else down_text)

    if structure["trend"] == "BULLISH":
        score += 1
        reasons.append("Swing structure bullish")
    elif structure["trend"] == "BEARISH":
        score -= 1
        reasons.append("Swing structure bearish")

    if score >= 3:
        bias = "BULLISH"
    elif score >= 1:
        bias = "MILD BULLISH"
    elif score <= -3:
        bias = "BEARISH"
    elif score <= -1:
        bias = "MILD BEARISH"
    else:
        bias = "SIDEWAYS / UNCLEAR"

    highs, lows = pivot_points(d.tail(180), 3, 3)
    tolerance = max(atr_v * 0.12, price * 0.00035)
    resistance = [x for x in cluster_prices([v for _, v in highs], tolerance) if x["price"] > price]
    support = [x for x in cluster_prices([v for _, v in lows], tolerance) if x["price"] < price]
    resistance.sort(key=lambda x: x["price"])
    support.sort(key=lambda x: -x["price"])

    return {
        "df": d, "price": price, "spot": spot, "atr": atr_v, "rsi": rsi,
        "bias": bias, "reasons": reasons, "structure": structure,
        "support": support[:2], "resistance": resistance[:2],
        "zones": detect_zones(d),
    }

# ---------------- SCENARIOS / RISK ----------------
def make_scenarios(a):
    p, av, bias = a["price"], a["atr"], a["bias"]
    near_support = a["support"][0]["price"] if a["support"] else p - av
    near_resistance = a["resistance"][0]["price"] if a["resistance"] else p + av
    next_support = a["support"][1]["price"] if len(a["support"]) > 1 else near_support - 0.8 * av
    next_resistance = a["resistance"][1]["price"] if len(a["resistance"]) > 1 else near_resistance + 0.8 * av

    target_up = near_resistance if near_resistance <= p + 1.5 * av else p + 1.2 * av
    target_down = near_support if near_support >= p - 1.5 * av else p - 1.2 * av

    if "BULLISH" in bias:
        primary = {
            "name": "Bullish conditional path",
            "points": [(p, "Now"), (max(p - 0.35 * av, near_support), "Pullback"),
                       (p + 0.35 * av, "Reclaim"), (target_up, "Target")],
            "condition": "Pullback ke baad support hold ho aur bullish candle confirmation mile.",
            "invalid": p - av,
        }
        alternate = {
            "name": "Bearish alternate path",
            "points": [(p, "Now"), (near_support, "Support test"), (next_support, "Tootay to")],
            "condition": "H1 candle support ke neeche close kare to bullish idea kamzor.",
            "invalid": near_support - 0.25 * av,
        }
    elif "BEARISH" in bias:
        primary = {
            "name": "Bearish conditional path",
            "points": [(p, "Now"), (min(p + 0.35 * av, near_resistance), "Pullback"),
                       (p - 0.35 * av, "Weakness"), (target_down, "Target")],
            "condition": "Resistance reject ho aur bearish candle confirmation mile.",
            "invalid": p + av,
        }
        alternate = {
            "name": "Bullish alternate path",
            "points": [(p, "Now"), (near_resistance, "Resistance test"), (next_resistance, "Tootay to")],
            "condition": "H1 candle resistance ke upar close kare to bearish idea kamzor.",
            "invalid": near_resistance + 0.25 * av,
        }
    else:
        primary = {
            "name": "Range scenario",
            "points": [(p, "Now"), (target_up, "Range high"), (p, "Mid"), (target_down, "Range low")],
            "condition": "Range ke andar confirmation ke baghair direction clear nahi.",
            "invalid": None,
        }
        alternate = {
            "name": "Breakout watch",
            "points": [(p, "Now"), (target_up, "Break watch"), (next_resistance, "Extension")],
            "condition": "H1 close range ke bahar aur retest confirmation zaroori.",
            "invalid": near_resistance,
        }
    return primary, alternate

def make_entry_plan(a):
    p, av = a["price"], a["atr"]
    direction = 1 if "BULLISH" in a["bias"] else -1 if "BEARISH" in a["bias"] else 0
    if direction == 0:
        return None

    side_name = "BULLISH" if direction > 0 else "BEARISH"
    matching = [z for z in a["zones"]
                if z["side"] == side_name
                and abs(p - (z["low"] + z["high"]) / 2) <= MAX_ZONE_ATR * av]
    if not matching:
        return None

    z = min(matching, key=lambda x: abs(p - (x["low"] + x["high"]) / 2))
    entry = (z["low"] + z["high"]) / 2
    stop = z["low"] - 0.35 * av if direction > 0 else z["high"] + 0.35 * av
    risk = abs(entry - stop)
    if risk <= 0:
        return None

    candidates = a["resistance"] if direction > 0 else a["support"]
    targets = [x["price"] for x in candidates
               if (x["price"] - entry) * direction >= MIN_RR * risk]
    if not targets:
        targets = [entry + direction * MIN_RR * risk,
                   entry + direction * (MIN_RR + 1) * risk]
    targets = sorted(targets, reverse=direction < 0)[:3]

    return {"side": "BUY scenario" if direction > 0 else "SELL scenario",
            "zone": z, "entry": entry, "stop": stop, "risk": risk, "targets": targets}

# ---------------- TEXT REPORTS ----------------
DISCLAIMER = (
    "⚠️ Taleemi technical analysis only, trading advice nahi.\n"
    "Price paths conditional scenarios hain, guarantee nahi.\n"
    "Liquidity levels chart-based estimates hain; actual pending/stop orders nahi."
)

def levels_text(items):
    if not items:
        return " Koi qareebi level identify nahi hua."
    return "\n".join(
        f" • {x['price']:.2f} (touches: {x['touches']}, {strength_text(x['touches'])})"
        for x in items
    )

def zones_text(zones, price=None):
    if not zones:
        return " Koi qareebi valid OB/FVG candidate nahi mila."
    lines = []
    for z in zones:
        line = f" • {z['side']} {z['kind']}: {z['low']:.2f} – {z['high']:.2f}"
        if price is not None:
            mid = (z["low"] + z["high"]) / 2
            dist = abs(price - mid)
            side = "neeche" if mid < price else "upar"
            line += f" (price se {dist:.0f} {side})"
        lines.append(line)
    return "\n".join(lines)

def weak_liquidity_note(a):
    levels = a["support"] + a["resistance"]
    if levels and all(x["touches"] <= 1 for x in levels):
        return "⚠️ Koi mazboot liquidity level nahi mila, saaray kamzor hain. In par zyada bharosa na karein."
    return ""

def price_line(a):
    if a.get("spot"):
        return f"Price: {a['price']:.2f} USD (spot, TradingView wali)"
    return f"Price: {a['price']:.2f} USD (⚠️ spot nahi mili, futures qeemat hai)"

def report(a):
    s = a["structure"]
    primary, alternate = make_scenarios(a)
    plan = make_entry_plan(a)

    lines = [
        "🥇 XAUUSD GOLD ANALYSIS BOT V6.2",
        price_line(a),
        f"Timeframe: H1 | Last candle: {time_text(a['df'].index[-1])}",
        f"RSI(14): {a['rsi']:.1f} | ATR(14): {a['atr']:.2f}",
        f"Market Bias: {a['bias']}",
        "",
        "📌 Bias ki wajah:",
        *[f" • {r}" for r in a["reasons"]],
        f"Market structure: {s['trend']}",
        "BOS: " + (f"{s['bos'][0]} @ {s['bos'][1]:.2f}" if s["bos"] else "No recent break"),
        "CHoCH: " + (f"{s['choch'][0]} @ {s['choch'][1]:.2f}" if s["choch"] else "No recent CHoCH"),
        "",
        "💧 Support / possible sell-side liquidity:",
        levels_text(a["support"]),
        "💧 Resistance / possible buy-side liquidity:",
        levels_text(a["resistance"]),
    ]
    note_weak = weak_liquidity_note(a)
    if note_weak:
        lines.append(note_weak)

    lines += [
        "",
        "🧱 OB / FVG candidates:",
        zones_text(a["zones"], a["price"]),
        "",
        "🧭 Possible price path, PRIMARY:",
        primary["name"],
        " → ".join(f"{label}: {price:.2f}" for price, label in primary["points"]),
        "Condition: " + primary["condition"],
        "Invalidation reference: " + (f"{primary['invalid']:.2f}" if primary["invalid"] else "Range ke bahar close"),
        "",
        "↔️ Alternate scenario:",
        alternate["name"],
        " → ".join(f"{label}: {price:.2f}" for price, label in alternate["points"]),
        "Condition: " + alternate["condition"],
        "",
        "🎯 Conditional zone plan (automatic signal nahi):",
    ]

    if plan:
        lines += [
            f"Side: {plan['side']}",
            f"Zone: {plan['zone']['low']:.2f} – {plan['zone']['high']:.2f}",
            f"Reference entry (zone midpoint): {plan['entry']:.2f}",
            f"Invalidation / SL reference: {plan['stop']:.2f}",
            f"Risk distance: {plan['risk']:.2f}",
        ]
        for i, target in enumerate(plan["targets"], 1):
            rr = abs(target - plan["entry"]) / plan["risk"]
            lines.append(f"TP{i}: {target:.2f} | Approx R:R 1:{rr:.2f}")
        lines.append("Entry se pehle lower timeframe confirmation aur spread check karein.")
    else:
        lines.append("Bias/zone alignment abhi clear nahi; WAIT scenario.")

    note = data_age_note(a["df"])
    if note:
        lines += ["", note]
    lines += ["", DISCLAIMER]
    return "\n".join(lines)

def short_report(a, heading):
    if heading == "price":
        note = data_age_note(a["df"])
        return (price_line(a) + f"\nLast H1 candle: {time_text(a['df'].index[-1])}"
                + (f"\n{note}" if note else ""))
    if heading == "bias":
        return (f"Bias: {a['bias']}\nStructure: {a['structure']['trend']}\n"
                f"RSI: {a['rsi']:.1f}\n" + "\n".join("• " + x for x in a["reasons"]))
    if heading == "liquidity":
        text = ("Possible support / sell-side proxy:\n" + levels_text(a["support"])
                + "\n\nPossible resistance / buy-side proxy:\n" + levels_text(a["resistance"]))
        note_weak = weak_liquidity_note(a)
        if note_weak:
            text += "\n\n" + note_weak
        return text + "\n\nActual order book liquidity is not available from this data source."
    if heading == "ob":
        return "OB candidates:\n" + zones_text(
            [z for z in a["zones"] if z["kind"] == "OB"], a["price"])
    if heading == "fvg":
        return "FVG candidates:\n" + zones_text(
            [z for z in a["zones"] if z["kind"] == "FVG"], a["price"])
    if heading == "entry":
        p = make_entry_plan(a)
        if not p:
            return "Abhi aligned conditional entry zone nahi mili. WAIT.\n" + DISCLAIMER
        return (f"{p['side']}\nZone: {p['zone']['low']:.2f} – {p['zone']['high']:.2f}\n"
                f"Reference entry: {p['entry']:.2f}\nSL reference: {p['stop']:.2f}\n"
                + "\n".join(f"TP{i}: {v:.2f}" for i, v in enumerate(p["targets"], 1))
                + "\nConfirmation zaroori hai.\n" + DISCLAIMER)
    if heading == "status":
        age = (pd.Timestamp.now(tz="UTC") - a["df"].index[-1]).total_seconds() / 60
        spot_text = f"{a['spot']:.2f}" if a.get("spot") else "nahi mili ⚠️"
        return (f"✅ Bot chal raha hai\nCandles loaded: {len(a['df'])}\n"
                f"Spot price: {spot_text}\n"
                f"Last candle: {time_text(a['df'].index[-1])}\n"
                f"Data age: {age:.0f} minutes")
    return report(a)

# ---------------- CHART ----------------
def spread_labels(items, min_gap):
    items = sorted(items, key=lambda x: x[0])
    for i in range(1, len(items)):
        if items[i][0] - items[i - 1][0] < min_gap:
            items[i][0] = items[i - 1][0] + min_gap
    return items

def build_chart(a, bars=90):
    d = a["df"].tail(bars)
    n = len(d)
    o, h, l, c = [d[k].to_numpy() for k in ["Open", "High", "Low", "Close"]]
    p, av = a["price"], a["atr"]
    primary, alternate = make_scenarios(a)
    plan = make_entry_plan(a)
    chart_zones = [z for z in a["zones"]
                   if abs((z["low"] + z["high"]) / 2 - p) <= CHART_ZONE_ATR * av]

    fig = Figure(figsize=(16, 9), dpi=150, facecolor="#0b1020")
    ax = fig.add_subplot(111)
    ax.set_facecolor("#111827")
    ax.tick_params(colors="#e5e7eb", labelsize=9)
    for sp in ax.spines.values():
        sp.set_color("#475569")
    ax.grid(True, color="#334155", alpha=0.4, linewidth=0.7)

    y_min, y_max = float(np.min(l)), float(np.max(h))
    extra = [v for v, _ in primary["points"] + alternate["points"]]
    if plan:
        extra += [plan["entry"], plan["stop"]] + plan["targets"]
    y_min, y_max = min(y_min, min(extra)), max(y_max, max(extra))
    pad = max((y_max - y_min) * 0.10, av * 0.5)
    y_min, y_max = y_min - pad, y_max + pad
    label_gap = (y_max - y_min) * 0.04

    times = d.index
    for i in range(1, n):
        gap_hours = (times[i] - times[i - 1]).total_seconds() / 3600
        if gap_hours > 6:
            ax.axvspan(i - 0.5, i + 0.5, facecolor="#334155", alpha=0.35, zorder=0)
            ax.text(i, y_max - label_gap * 0.5, "MARKET BAND\nweekend/chhutti",
                    color="#cbd5e1", fontsize=7.5, ha="center", va="top",
                    fontweight="bold", zorder=2)

    ax.axvspan(n, n + 42, facecolor="#1e293b", alpha=0.55, zorder=0)
    ax.axvline(n, color="#64748b", linestyle="--", linewidth=1)
    ax.text(n + 21, y_max - label_gap * 0.4, "SCENARIO AREA (future data nahi)",
            color="#94a3b8", fontsize=9, ha="center", va="top", fontweight="bold")

    zone_labels = []
    for z in chart_zones:
        color = "#16a34a" if z["side"] == "BULLISH" else "#ef4444"
        start = max(0, n - 45)
        ax.add_patch(Rectangle(
            (start, z["low"]), n + 42 - start, z["high"] - z["low"],
            facecolor=color, edgecolor=color, alpha=0.16,
            linestyle="--" if z["kind"] == "FVG" else "-",
            linewidth=1.4, zorder=1))
        zone_labels.append([(z["low"] + z["high"]) / 2,
                            f"{z['side']} {z['kind']} {z['low']:.1f} - {z['high']:.1f}", color])
    for y, text, color in spread_labels(zone_labels, label_gap):
        ax.text(n + 32, y, text, color="white", fontsize=8.5, va="center",
                fontweight="bold", zorder=12,
                bbox=dict(facecolor=color, edgecolor="none", alpha=0.85, pad=2.5))

    for i in range(n):
        color = "#22c55e" if c[i] >= o[i] else "#ef4444"
        ax.vlines(i, l[i], h[i], color=color, linewidth=0.9, zorder=3)
        bottom = min(o[i], c[i])
        height = max(abs(c[i] - o[i]), av * 0.008)
        ax.add_patch(Rectangle((i - 0.31, bottom), 0.62, height,
                               facecolor=color, edgecolor=color, zorder=4))

    x = np.arange(n)
    ax.plot(x, d["EMA20"].to_numpy(), color="#facc15", linewidth=1.3, zorder=5)
    ax.plot(x, d["EMA50"].to_numpy(), color="#e879f9", linewidth=1.3, zorder=5)

    liq_labels = []
    near_price_note = ""
    for lv in a["support"]:
        if not (y_min <= lv["price"] <= y_max):
            continue
        ax.axhline(lv["price"], color="#38bdf8", linestyle=":", alpha=0.9, linewidth=1.1)
        if abs(lv["price"] - p) <= 0.2 * av:
            near_price_note = f" | support {lv['price']:.2f} qareeb hai"
        else:
            liq_labels.append([lv["price"],
                               f"LIQUIDITY support {lv['price']:.2f} ({strength_text(lv['touches'])})",
                               "#0369a1"])
    for lv in a["resistance"]:
        if not (y_min <= lv["price"] <= y_max):
            continue
        ax.axhline(lv["price"], color="#f59e0b", linestyle=":", alpha=0.9, linewidth=1.1)
        if abs(lv["price"] - p) <= 0.2 * av:
            near_price_note = f" | resistance {lv['price']:.2f} qareeb hai"
        else:
            liq_labels.append([lv["price"],
                               f"LIQUIDITY resistance {lv['price']:.2f} ({strength_text(lv['touches'])})",
                               "#b45309"])
    for y, text, color in spread_labels(liq_labels, label_gap):
        ax.text(0.5, y, f" {text} ", color="white", fontsize=8.5, va="center",
                fontweight="bold", zorder=12,
                bbox=dict(facecolor=color, edgecolor="none", alpha=0.9, pad=2.5))

    ax.axhline(p, color="white", linestyle=":", linewidth=1.4, zorder=6)
    ax.text(0.5, p, f" NOW {p:.2f}{near_price_note} ", color="#111827", fontsize=9,
            va="bottom", fontweight="bold",
            bbox=dict(facecolor="white", edgecolor="none", pad=2), zorder=13)

    def draw_path(path, color, linestyle, offset, skip_first_label=False):
        pts = path["points"]
        xs = [n + 3 + i * 8 for i in range(len(pts))]
        ys = [v for v, _ in pts]
        ax.plot(xs, ys, color=color, linestyle=linestyle, linewidth=2.6,
                marker="o", markersize=5, zorder=10)
        for j in range(len(xs) - 1):
            ax.annotate("", xy=(xs[j + 1], ys[j + 1]), xytext=(xs[j], ys[j]),
                        arrowprops=dict(arrowstyle="->", color=color, lw=1.7,
                                        linestyle=linestyle), zorder=10)
        for j, (xx, yy) in enumerate(zip(xs, ys)):
            if skip_first_label and j == 0:
                continue
            ax.annotate(f"{pts[j][1]}\n{yy:.1f}", (xx, yy),
                        xytext=(0, offset), textcoords="offset points",
                        color=color, fontsize=8.5, ha="center", fontweight="bold",
                        zorder=11,
                        arrowprops=dict(arrowstyle="-", color=color, lw=0.8),
                        bbox=dict(facecolor="#0b1020", edgecolor=color, alpha=0.9, pad=2))

    draw_path(primary, "#f8fafc", "--", 30)
    draw_path(alternate, "#c4b5fd", ":", -46, skip_first_label=True)
    ax.text(n + 14, y_max - label_gap * 1.4, "Safed = primary path",
            color="#f8fafc", fontsize=8.5, ha="center", fontweight="bold")
    ax.text(n + 14, y_max - label_gap * 2.2, "Jamni = alternate path",
            color="#c4b5fd", fontsize=8.5, ha="center", fontweight="bold")

    if plan:
        plan_labels = [[plan["entry"], f"ENTRY {plan['entry']:.2f}", "#15803d"],
                       [plan["stop"], f"SL {plan['stop']:.2f}", "#b91c1c"]]
        ax.axhline(plan["entry"], color="#22c55e", linewidth=1.6, zorder=7)
        ax.axhline(plan["stop"], color="#ef4444", linewidth=1.6, zorder=7)
        for i, val in enumerate(plan["targets"], 1):
            ax.axhline(val, color="#60a5fa", linewidth=1.4, linestyle="--", zorder=7)
            plan_labels.append([val, f"TP{i} {val:.2f}", "#1d4ed8"])
        for y, text, color in spread_labels(plan_labels, label_gap):
            ax.text(n + 1, y, f" {text} ", color="white", fontsize=8.5, va="center",
                    fontweight="bold", zorder=12,
                    bbox=dict(facecolor=color, edgecolor="none", alpha=0.9, pad=2.5))
    else:
        ax.text(n + 1, y_min + label_gap, " ENTRY PLAN NAHI, WAIT ", color="white",
                fontsize=9, va="center", fontweight="bold", zorder=12,
                bbox=dict(facecolor="#475569", edgecolor="none", alpha=0.9, pad=3))

    ticks = np.unique(np.linspace(0, n - 1, 8).astype(int))
    ax.set_xticks(ticks)
    ax.set_xticklabels([time_text(d.index[i]) for i in ticks],
                       rotation=15, ha="right", fontsize=8)
    ax.set_xlim(-1, n + 42)
    ax.set_ylim(y_min, y_max)
    ax.set_title(f"XAUUSD Spot Gold | H1 | {a['bias']} | Price {p:.2f} | RSI {a['rsi']:.0f}",
                 color="white", fontsize=14, fontweight="bold")
    ax.set_xlabel("Time (Pakistan) | Right side illustrative scenario hai, future market data nahi",
                  color="#cbd5e1")
    ax.set_ylabel("Price (USD/oz)", color="#cbd5e1")

    legend = [
        Line2D([0], [0], color="#f8fafc", linestyle="--", label="Primary possible path"),
        Line2D([0], [0], color="#c4b5fd", linestyle=":", label="Alternate scenario"),
        Line2D([0], [0], color="#38bdf8", linestyle=":", label="Support liquidity proxy"),
        Line2D([0], [0], color="#f59e0b", linestyle=":", label="Resistance liquidity proxy"),
    ]
    if chart_zones:
        legend += [
            Line2D([0], [0], color="#16a34a", label="Bullish OB/FVG zone"),
            Line2D([0], [0], color="#ef4444", label="Bearish OB/FVG zone"),
        ]
    legend += [
        Line2D([0], [0], color="#facc15", label="EMA20"),
        Line2D([0], [0], color="#e879f9", label="EMA50"),
    ]
    ax.legend(handles=legend, loc="upper left", facecolor="#111827",
              edgecolor="#475569", labelcolor="white", fontsize=8.5)

    fig.text(0.5, 0.015,
             "Educational only | Paths conditional scenarios hain, predictions nahi | Spot price XAUS se",
             ha="center", color="#cbd5e1", fontsize=9)
    fig.subplots_adjust(bottom=0.18, right=0.97, top=0.91)

    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight", facecolor=fig.get_facecolor())
    buf.seek(0)
    return buf

# ---------------- TELEGRAM HANDLERS ----------------
HELP = (
    "🥇 XAUUSD GOLD ANALYSIS BOT V6.2\n\n"
    "/final — Complete analysis + chart\n"
    "/chart — Chart with possible price paths\n"
    "/price — Spot price (TradingView wali)\n"
    "/bias — Market bias\n"
    "/liquidity — Support/resistance proxies\n"
    "/ob — Order Block candidates\n"
    "/fvg — Fair Value Gap candidates\n"
    "/entry — Conditional zone plan\n"
    "/status — Bot aur data ki halat\n"
    "/help — Commands\n\n"
    "Symbol: XAU/USD spot (candles futures se, spot par shift ki hui)\n"
    + DISCLAIMER
)

def load_analysis():
    df = download_data()
    if df is None:
        return None
    df, spot = shift_to_spot(df)
    return analyse_market(df, spot=spot)

async def get_analysis():
    return await asyncio.to_thread(load_analysis)

async def safe_text(update, text):
    msg = update.effective_message
    if msg:
        for start in range(0, len(text), TELEGRAM_LIMIT):
            await msg.reply_text(text[start:start + TELEGRAM_LIMIT])

def command_name(update):
    text = update.effective_message.text or ""
    return text.split()[0].lstrip("/").split("@")[0].lower()

async def start_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await safe_text(update, HELP)

async def report_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if not msg:
        return
    try:
        await msg.chat.send_action(ChatAction.TYPING)
    except Exception:
        pass
    a = await get_analysis()
    if a is None:
        await safe_text(update, "XAUUSD data abhi nahi mil raha. Kuch dair baad dobara try karein.")
        return
    cmd = command_name(update)
    await safe_text(update, report(a) if cmd == "final" else short_report(a, cmd))

async def chart_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if not msg:
        return
    if _chart_semaphore.locked():
        await msg.reply_text("Ek chart pehle se ban raha hai, chand second baad dobara try karein.")
        return
    async with _chart_semaphore:
        try:
            await msg.chat.send_action(ChatAction.UPLOAD_PHOTO)
            a = await get_analysis()
            if a is None:
                await msg.reply_text("XAUUSD data abhi nahi mil raha. Baad mein try karein.")
                return
            photo = await asyncio.to_thread(build_chart, a)
            await msg.reply_photo(
                photo=photo,
                caption=("XAUUSD H1, possible primary + alternate paths.\n"
                         "Dashed paths sirf conditional scenarios hain; actual future candles nahi.\n"
                         "Liquidity = support/resistance proxy, actual order book data nahi."),
            )
        except Exception:
            log.exception("Chart command failed")
            await msg.reply_text("Chart banane mein masla aaya. Logs check karein aur dobara try karein.")

async def error_handler(update, context):
    log.error("Telegram update error: %s", context.error)

def main():
    token = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("BOT_TOKEN environment variable set nahi hai.")
    app = ApplicationBuilder().token(token).build()
    app.add_handler(CommandHandler(["start", "help"], start_handler))
    app.add_handler(CommandHandler("chart", chart_handler))
    for name in ["final", "price", "bias", "liquidity", "ob", "fvg", "entry", "status"]:
        app.add_handler(CommandHandler(name, report_handler))
    app.add_error_handler(error_handler)
    log.info("XAUUSD Gold Analysis Bot V6.2 starting")
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
