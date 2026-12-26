"""
GOLD ANALYSIS BOT V4.0
Educational XAUUSD (spot gold) analysis bot.
Data source: XAUS XAU/USD chart API (no API key required).
Important: market data may be delayed/incomplete. This bot does not access broker order-flow,
real stop orders, or guaranteed future prices. Liquidity levels are technical proxies.
"""

import asyncio
import io
import json
import logging
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import numpy as np
import pandas as pd
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle
from matplotlib.lines import Line2D

from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes

# ---------------- SETTINGS ----------------

SYMBOL = "xau"               # XAUS chart API symbol for spot Gold / USD
INTERVAL = "1h"
PERIOD = "3mo"                # XAUS supports up to 3 months for 1h candles
DATA_URL = "https://xaus.com/api/v1/chart"
TIMEZONE = "Asia/Karachi"
CACHE_SECONDS = 90
TELEGRAM_LIMIT = 3900

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("goldbot")

_cache = {"time": 0.0, "df": None}


# ---------------- DATA ----------------

def download_data(force=False):
    """Fetch XAU/USD 1-hour OHLC candles from XAUS without an API key."""
    now = time.time()
    if not force and _cache["df"] is not None and now - _cache["time"] < CACHE_SECONDS:
        return _cache["df"].copy()

    params = urllib.parse.urlencode({
        "symbol": SYMBOL,
        "range": PERIOD,
        "interval": INTERVAL,
    })
    url = f"{DATA_URL}?{params}"
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; GoldAnalysisBot/4.0)",
            "Accept": "application/json",
        },
    )

    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))

        if not isinstance(payload, dict):
            log.error("XAUS returned an unexpected response type")
            return _cache["df"].copy() if _cache["df"] is not None else None

        data_state = payload.get("data_state") or {}
        if data_state.get("status") == "unavailable":
            log.error("XAUS chart data is currently unavailable: %s", data_state)
            return _cache["df"].copy() if _cache["df"] is not None else None

        points = payload.get("points") or []
        if not points:
            log.error("XAUS returned no XAU/USD chart candles")
            return _cache["df"].copy() if _cache["df"] is not None else None

        df = pd.DataFrame(points)
        required = ["t", "o", "h", "l", "c"]
        if not all(column in df.columns for column in required):
            log.error("XAUS response is missing OHLC fields: %s", list(df.columns))
            return _cache["df"].copy() if _cache["df"] is not None else None

        # XAUS chart timestamps are Unix seconds; convert them to UTC.
        timestamps = pd.to_numeric(df["t"], errors="coerce")
        df["Date"] = pd.to_datetime(timestamps, unit="s", utc=True, errors="coerce")
        df = df.rename(columns={
            "o": "Open",
            "h": "High",
            "l": "Low",
            "c": "Close",
        })
        df = df.set_index("Date")
        for column in ("Open", "High", "Low", "Close"):
            df[column] = pd.to_numeric(df[column], errors="coerce")

        df = df[["Open", "High", "Low", "Close"]].dropna()
        df = df[~df.index.duplicated(keep="last")].sort_index()
        if len(df) < 80:
            log.warning("XAUS returned too few valid candles: %s", len(df))
            return _cache["df"].copy() if _cache["df"] is not None else None

        # Do not silently label a non-hourly response as H1 data.
        if payload.get("interval") not in (None, "1h"):
            log.error("XAUS returned unexpected interval: %s", payload.get("interval"))
            return _cache["df"].copy() if _cache["df"] is not None else None

        _cache.update(time=now, df=df.copy())
        log.info(
            "Loaded %s XAU/USD H1 candles from XAUS; data_state=%s; source=%s",
            len(df), data_state.get("status", "unspecified"), data_state.get("source", "unspecified")
        )
        return df

    except urllib.error.HTTPError as exc:
        log.error("XAUS HTTP error %s: %s", exc.code, exc.reason)
    except urllib.error.URLError as exc:
        log.error("XAUS connection error: %s", exc.reason)
    except Exception:
        log.exception("XAUS market data download failed")

    return _cache["df"].copy() if _cache["df"] is not None else None


def latest_price(df):
    return float(df["Close"].iloc[-1])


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
        if age_hours > 4:
            return f"⚠️ Data warning: aakhri candle taqreeban {age_hours:.1f} ghantay purani hai."
    except Exception:
        pass
    return ""


# ---------------- INDICATORS ----------------

def add_indicators(df):
    d = df.copy()
    close = d["Close"]
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(14).mean()
    loss = (-delta.clip(upper=0)).rolling(14).mean()
    rs = gain / loss.replace(0, np.nan)
    d["RSI"] = 100 - (100 / (1 + rs))
    prev = close.shift(1)
    tr = pd.concat([
        d["High"] - d["Low"],
        (d["High"] - prev).abs(),
        (d["Low"] - prev).abs()
    ], axis=1).max(axis=1)
    d["ATR"] = tr.rolling(14).mean()
    d["EMA20"] = close.ewm(span=20, adjust=False).mean()
    d["EMA50"] = close.ewm(span=50, adjust=False).mean()
    d["EMA200"] = close.ewm(span=200, adjust=False).mean()
    return d


def pivot_points(df, left=3, right=3):
    highs, lows = [], []
    h = df["High"].to_numpy()
    l = df["Low"].to_numpy()
    for i in range(left, len(df) - right):
        if h[i] >= np.max(h[i-left:i+right+1]):
            highs.append((i, float(h[i])))
        if l[i] <= np.min(l[i-left:i+right+1]):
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


def detect_structure(df):
    highs, lows = pivot_points(df.tail(180), 3, 3)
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

    price = float(df["Close"].iloc[-1])
    last_high = highs[-1][1]
    last_low = lows[-1][1]
    if price > last_high:
        result["bos"] = ("Bullish BOS", last_high)
        if result["trend"] == "BEARISH":
            result["choch"] = ("Bullish CHoCH", last_high)
    elif price < last_low:
        result["bos"] = ("Bearish BOS", last_low)
        if result["trend"] == "BULLISH":
            result["choch"] = ("Bearish CHoCH", last_low)
    return result


def detect_zones(df, max_zones=3):
    """Rule-based OB/FVG candidates; not institutional order-flow data."""
    d = df.tail(180).reset_index()
    zones = []
    atr_series = add_indicators(df)["ATR"].tail(180).to_numpy()

    # Three-candle FVGs
    for i in range(2, len(d)):
        atr_v = atr_series[i] if i < len(atr_series) else np.nan
        if not np.isfinite(atr_v) or atr_v <= 0:
            continue
        if float(d.loc[i, "Low"]) - float(d.loc[i-2, "High"]) > 0.18 * atr_v:
            lo, hi = float(d.loc[i-2, "High"]), float(d.loc[i, "Low"])
            later = d.loc[i+1:]
            if later.empty or not (later["Low"] <= lo).any():
                zones.append({"kind": "FVG", "side": "BULLISH", "low": lo, "high": hi, "index": i})
        if float(d.loc[i-2, "Low"]) - float(d.loc[i, "High"]) > 0.18 * atr_v:
            lo, hi = float(d.loc[i, "High"]), float(d.loc[i-2, "Low"])
            later = d.loc[i+1:]
            if later.empty or not (later["High"] >= hi).any():
                zones.append({"kind": "FVG", "side": "BEARISH", "low": lo, "high": hi, "index": i})

    # Simple displacement-based OB candidates
    for i in range(15, len(d)-1):
        av = atr_series[i] if i < len(atr_series) else np.nan
        if not np.isfinite(av) or av <= 0:
            continue
        o, c = float(d.loc[i, "Open"]), float(d.loc[i, "Close"])
        no, nc = float(d.loc[i+1, "Open"]), float(d.loc[i+1, "Close"])
        nh, nl = float(d.loc[i+1, "High"]), float(d.loc[i+1, "Low"])
        if c < o and nc > no and (nc-no) > 1.0*av and nc > float(d.loc[i, "High"]):
            lo, hi = float(d.loc[i, "Low"]), o
            if not (d.loc[i+2:, "Close"] < lo).any():
                zones.append({"kind": "OB", "side": "BULLISH", "low": lo, "high": hi, "index": i})
        elif c > o and nc < no and (no-nc) > 1.0*av and nc < float(d.loc[i, "Low"]):
            lo, hi = o, float(d.loc[i, "High"])
            if not (d.loc[i+2:, "Close"] > hi).any():
                zones.append({"kind": "OB", "side": "BEARISH", "low": lo, "high": hi, "index": i})

    price = float(df["Close"].iloc[-1])
    valid = [z for z in zones if (z["side"] == "BULLISH" and z["low"] < price)
             or (z["side"] == "BEARISH" and z["high"] > price)]
    valid.sort(key=lambda z: abs(price - (z["low"] + z["high"]) / 2))
    return valid[:max_zones*2]


def analyse_market(df):
    d = add_indicators(df)
    price = float(d["Close"].iloc[-1])
    atr_v = float(d["ATR"].iloc[-1]) if pd.notna(d["ATR"].iloc[-1]) else price*0.002
    rsi = float(d["RSI"].iloc[-1]) if pd.notna(d["RSI"].iloc[-1]) else 50.0
    structure = detect_structure(d)

    score, reasons = 0, []
    if price > float(d["EMA20"].iloc[-1]):
        score += 1; reasons.append("Price EMA20 se upar")
    else:
        score -= 1; reasons.append("Price EMA20 se neeche")
    if float(d["EMA20"].iloc[-1]) > float(d["EMA50"].iloc[-1]):
        score += 1; reasons.append("EMA20, EMA50 se upar")
    else:
        score -= 1; reasons.append("EMA20, EMA50 se neeche")
    if price > float(d["EMA200"].iloc[-1]):
        score += 1; reasons.append("Price EMA200 se upar")
    else:
        score -= 1; reasons.append("Price EMA200 se neeche")
    if structure["trend"] == "BULLISH":
        score += 1; reasons.append("Swing structure bullish")
    elif structure["trend"] == "BEARISH":
        score -= 1; reasons.append("Swing structure bearish")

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
    tolerance = max(atr_v*0.12, price*0.00035)
    resistance = [x for x in cluster_prices([v for _, v in highs], tolerance) if x["price"] > price]
    support = [x for x in cluster_prices([v for _, v in lows], tolerance) if x["price"] < price]
    resistance.sort(key=lambda x: x["price"])
    support.sort(key=lambda x: -x["price"])

    zones = detect_zones(d)
    return {
        "df": d, "price": price, "atr": atr_v, "rsi": rsi, "bias": bias,
        "reasons": reasons, "structure": structure,
        "support": support[:3], "resistance": resistance[:3], "zones": zones,
    }


# ---------------- SCENARIOS / RISK ----------------

def make_scenarios(a):
    """Illustrative conditional paths, not a prediction or signal."""
    p, av = a["price"], a["atr"]
    bias = a["bias"]
    supports, resistances = a["support"], a["resistance"]
    near_support = supports[0]["price"] if supports else p - 1.0*av
    near_resistance = resistances[0]["price"] if resistances else p + 1.0*av

    if "BULLISH" in bias and bias != "SIDEWAYS / UNCLEAR":
        primary = {
            "name": "Bullish conditional path",
            "points": [(p, "Now"), (max(p-0.35*av, near_support), "Possible pullback"),
                       (p+0.35*av, "Reclaim area"), (near_resistance, "Resistance / target area")],
            "condition": "Pullback ke baad support hold ho aur bullish candle confirmation mile.",
            "invalid": p-1.0*av,
        }
        alternate = {
            "name": "Bearish alternate path",
            "points": [(p, "Now"), (p-0.45*av, "Weakness"), (near_support, "Support test")],
            "condition": "H1 candle support ke neeche close kare to bullish idea kamzor.",
            "invalid": near_support-0.25*av,
        }
    elif "BEARISH" in bias:
        primary = {
            "name": "Bearish conditional path",
            "points": [(p, "Now"), (min(p+0.35*av, near_resistance), "Possible pullback"),
                       (p-0.35*av, "Weakness"), (near_support, "Support / target area")],
            "condition": "Resistance reject ho aur bearish candle confirmation mile.",
            "invalid": p+1.0*av,
        }
        alternate = {
            "name": "Bullish alternate path",
            "points": [(p, "Now"), (p+0.45*av, "Strength"), (near_resistance, "Resistance test")],
            "condition": "H1 candle resistance ke upar close kare to bearish idea kamzor.",
            "invalid": near_resistance+0.25*av,
        }
    else:
        primary = {
            "name": "Range scenario",
            "points": [(p, "Now"), (near_resistance, "Range high"), (p, "Mid-range"),
                       (near_support, "Range low")],
            "condition": "Range ke andar confirmation ke baghair direction clear nahi.",
            "invalid": None,
        }
        alternate = {
            "name": "Breakout watch",
            "points": [(p, "Now"), (near_resistance, "Upside break watch"),
                       (near_resistance+0.6*av, "Possible extension")],
            "condition": "H1 close range ke bahar aur retest confirmation zaroori.",
            "invalid": near_resistance,
        }
    return primary, alternate


def make_entry_plan(a):
    p, av = a["price"], a["atr"]
    direction = 1 if "BULLISH" in a["bias"] else -1 if "BEARISH" in a["bias"] else 0
    if direction == 0:
        return None
    matching = [z for z in a["zones"] if z["side"] == ("BULLISH" if direction > 0 else "BEARISH")]
    if not matching:
        return None
    z = min(matching, key=lambda x: abs(p-(x["low"]+x["high"])/2))
    entry = (z["low"]+z["high"])/2
    stop = z["low"]-0.35*av if direction > 0 else z["high"]+0.35*av
    risk = abs(entry-stop)
    if risk <= 0:
        return None
    candidates = a["resistance"] if direction > 0 else a["support"]
    targets = [x["price"] for x in candidates if (x["price"]-entry)*direction > risk*0.5]
    if not targets:
        targets = [entry + direction*2*risk]
    targets = sorted(targets, reverse=direction < 0)[:3]
    return {"side": "BUY scenario" if direction > 0 else "SELL scenario",
            "zone": z, "entry": entry, "stop": stop, "risk": risk, "targets": targets}


# ---------------- TEXT REPORTS ----------------

DISCLAIMER = (
    "⚠️ Taleemi technical analysis only — trading advice nahi.\n"
    "Price paths conditional scenarios hain, guarantee nahi.\n"
    "Liquidity levels chart-based estimates hain; actual pending/stop orders nahi."
)


def levels_text(items):
    if not items:
        return "  Koi qareebi level identify nahi hua."
    return "\n".join(f"  • {x['price']:.2f} (touches: {x['touches']})" for x in items)


def zones_text(zones):
    if not zones:
        return "  Koi qareebi valid OB/FVG candidate nahi mila."
    return "\n".join(
        f"  • {z['side']} {z['kind']}: {z['low']:.2f} – {z['high']:.2f}"
        for z in zones
    )


def report(a, include_plan=True):
    s = a["structure"]
    primary, alternate = make_scenarios(a)
    plan = make_entry_plan(a)
    lines = [
        "🥇 XAUUSD GOLD ANALYSIS BOT V4.0",
        f"Price: {a['price']:.2f} USD",
        f"Timeframe: H1 | Last candle: {time_text(a['df'].index[-1])}",
        f"RSI(14): {a['rsi']:.1f} | ATR(14): {a['atr']:.2f}",
        f"Market Bias: {a['bias']}",
        "",
        "📌 Bias ki wajah:",
        *[f"  • {r}" for r in a["reasons"]],
        f"Market structure: {s['trend']}",
        f"BOS: {s['bos'][0] + ' @ ' + format(s['bos'][1], '.2f') if s['bos'] else 'No confirmed break'}",
        f"CHoCH: {s['choch'][0] + ' @ ' + format(s['choch'][1], '.2f') if s['choch'] else 'No confirmed CHoCH'}",
        "",
        "💧 Support / possible sell-side liquidity:",
        levels_text(a["support"]),
        "💧 Resistance / possible buy-side liquidity:",
        levels_text(a["resistance"]),
        "",
        "🧱 OB / FVG candidates:",
        zones_text(a["zones"]),
        "",
        "🧭 Possible price path — PRIMARY:",
        primary["name"],
        " → ".join(f"{label}: {price:.2f}" for price, label in primary["points"]),
        "Condition: " + primary["condition"],
        "Invalidation reference: " + (f"{primary['invalid']:.2f}" if primary["invalid"] else "Range ke bahar close"),
        "",
        "↔️ Alternate scenario:",
        " → ".join(f"{label}: {price:.2f}" for price, label in alternate["points"]),
        "Condition: " + alternate["condition"],
    ]
    if include_plan:
        lines += ["", "🎯 Conditional zone plan (automatic signal nahi):"]
        if plan:
            lines += [
                f"Side: {plan['side']}",
                f"Zone: {plan['zone']['low']:.2f} – {plan['zone']['high']:.2f}",
                f"Reference entry (zone midpoint): {plan['entry']:.2f}",
                f"Invalidation / SL reference: {plan['stop']:.2f}",
                f"Risk distance: {plan['risk']:.2f}",
            ]
            for i, target in enumerate(plan["targets"], 1):
                rr = abs(target-plan["entry"])/plan["risk"]
                lines.append(f"TP{i}: {target:.2f} | Approx R:R 1:{rr:.2f}")
            lines.append("Entry se pehle lower timeframe confirmation aur spread check karein.")
        else:
            lines.append("Bias/zone alignment abhi clear nahi; WAIT scenario.")
    lines += ["", data_age_note(a["df"]), DISCLAIMER]
    return "\n".join(x for x in lines if x is not None)


def short_report(a, heading):
    if heading == "price":
        return f"XAUUSD Spot reference: {a['price']:.2f} USD\nLast H1 candle: {time_text(a['df'].index[-1])}\n{data_age_note(a['df'])}"
    if heading == "bias":
        return f"Bias: {a['bias']}\nStructure: {a['structure']['trend']}\nRSI: {a['rsi']:.1f}\n" + "\n".join("• "+x for x in a["reasons"])
    if heading == "liquidity":
        return "Possible support / sell-side proxy:\n"+levels_text(a["support"])+"\n\nPossible resistance / buy-side proxy:\n"+levels_text(a["resistance"])+"\n\nActual order book liquidity is not available from this data source."
    if heading == "ob":
        return "OB / FVG candidates:\n"+zones_text([z for z in a["zones"] if z["kind"] == "OB"])
    if heading == "fvg":
        return "FVG candidates:\n"+zones_text([z for z in a["zones"] if z["kind"] == "FVG"])
    if heading == "entry":
        p = make_entry_plan(a)
        if not p:
            return "Abhi aligned conditional entry zone nahi mili. WAIT.\n"+DISCLAIMER
        return (f"{p['side']}\nZone: {p['zone']['low']:.2f} – {p['zone']['high']:.2f}\n"
                f"Reference entry: {p['entry']:.2f}\nSL reference: {p['stop']:.2f}\n"
                + "\n".join(f"TP{i}: {v:.2f}" for i, v in enumerate(p["targets"],1))
                + "\nConfirmation zaroori hai.\n"+DISCLAIMER)
    return report(a)


# ---------------- CHART ----------------

def build_chart(a, bars=110):
    d = a["df"].tail(bars)
    n = len(d)
    x = np.arange(n)
    o, h, l, c = [d[k].to_numpy() for k in ["Open", "High", "Low", "Close"]]
    p, av = a["price"], a["atr"]
    primary, alternate = make_scenarios(a)
    plan = make_entry_plan(a)

    fig = Figure(figsize=(15, 9), dpi=150, facecolor="#0b1020")
    ax = fig.add_subplot(111)
    ax.set_facecolor("#111827")
    ax.tick_params(colors="#e5e7eb", labelsize=8)
    for sp in ax.spines.values():
        sp.set_color("#475569")
    ax.grid(True, color="#334155", alpha=0.45, linewidth=0.7)

    y_min, y_max = float(np.min(l)), float(np.max(h))
    projection_values = [v for v, _ in primary["points"]+alternate["points"]]
    if plan:
        projection_values += [plan["entry"], plan["stop"]] + plan["targets"]
    y_min = min(y_min, min(projection_values))
    y_max = max(y_max, max(projection_values))
    pad = max((y_max-y_min)*0.10, av*0.5)
    y_min, y_max = y_min-pad, y_max+pad

    # zones
    for z in a["zones"]:
        color = "#16a34a" if z["side"] == "BULLISH" else "#ef4444"
        start = max(0, n-35)
        ax.add_patch(Rectangle((start, z["low"]), n+35-start, z["high"]-z["low"],
                               facecolor=color, edgecolor=color, alpha=0.18,
                               linestyle="--" if z["kind"] == "FVG" else "-",
                               linewidth=1.4, zorder=1))
        ax.text(n+1, (z["low"]+z["high"])/2,
                f"{z['side']} {z['kind']} {z['low']:.1f}-{z['high']:.1f}",
                color=color, fontsize=7.5, va="center", zorder=7)

    # candlesticks
    up = c >= o
    for i in range(n):
        color = "#22c55e" if up[i] else "#ef4444"
        ax.vlines(i, l[i], h[i], color=color, linewidth=0.9, zorder=3)
        bottom = min(o[i], c[i])
        height = max(abs(c[i]-o[i]), av*0.008)
        ax.add_patch(Rectangle((i-0.31, bottom), 0.62, height,
                               facecolor=color, edgecolor=color, linewidth=0.6, zorder=4))

    # current price and support/resistance
    ax.axhline(p, color="white", linestyle=":", linewidth=1.2, zorder=5)
    ax.text(0.5, p, f" NOW {p:.2f} ", color="#111827", fontsize=8, va="bottom",
            bbox=dict(facecolor="white", edgecolor="none", pad=2), zorder=8)
    for label, levels, color in [
        ("Support proxy", a["support"], "#38bdf8"),
        ("Resistance proxy", a["resistance"], "#f59e0b")
    ]:
        for lv in levels:
            if y_min <= lv["price"] <= y_max:
                ax.axhline(lv["price"], color=color, linestyle=":", alpha=0.8, linewidth=0.9)
                ax.text(0.5, lv["price"], f" {label} {lv['price']:.2f} ",
                        color=color, fontsize=7, va="bottom")

    # projection path: dashed line + arrows; separate alternate dashed path
    def draw_path(path, color, linestyle, label, y_offset=0):
        pts = path["points"]
        xs = [n+2+i*8 for i in range(len(pts))]
        ys = [v for v, _ in pts]
        ax.plot(xs, ys, color=color, linestyle=linestyle, linewidth=2.2,
                marker="o", markersize=4, label=label, zorder=9)
        for j, (xx, yy) in enumerate(zip(xs, ys)):
            ax.annotate(pts[j][1], (xx, yy), xytext=(4, 7 if j%2==0 else -13),
                        textcoords="offset points", color=color, fontsize=7, zorder=10)
        for j in range(len(xs)-1):
            ax.annotate("", xy=(xs[j+1], ys[j+1]), xytext=(xs[j], ys[j]),
                        arrowprops=dict(arrowstyle="->", color=color, lw=1.4,
                                        linestyle=linestyle), zorder=9)

    draw_path(primary, "#f8fafc", "--", "Primary possible path")
    draw_path(alternate, "#a78bfa", ":", "Alternate scenario")

    if plan:
        for val, color, label in [
            (plan["entry"], "#22c55e", "Entry reference"),
            (plan["stop"], "#ef4444", "SL / invalidation"),
        ]:
            ax.axhline(val, color=color, linewidth=1.5, linestyle="-", zorder=6)
            ax.text(n+2, val, f"{label} {val:.2f}", color=color, fontsize=8, va="center")
        for i, val in enumerate(plan["targets"], 1):
            ax.axhline(val, color="#60a5fa", linewidth=1.3, linestyle="--", zorder=6)
            ax.text(n+2, val, f"TP{i} {val:.2f}", color="#60a5fa", fontsize=8, va="center")

    ticks = np.unique(np.linspace(0, n-1, 8).astype(int))
    ax.set_xticks(ticks)
    ax.set_xticklabels([time_text(d.index[i]) for i in ticks], rotation=15, ha="right", fontsize=7)
    ax.set_xlim(-1, n+38)
    ax.set_ylim(y_min, y_max)
    ax.set_title(f"XAUUSD Spot Gold | H1 | {a['bias']} | Price {p:.2f}",
                 color="white", fontsize=13, fontweight="bold")
    ax.set_xlabel("Time (Pakistan) — right side is illustrative scenario, not future market data",
                  color="#cbd5e1")
    ax.set_ylabel("Price (USD/oz)", color="#cbd5e1")

    legend = [
        Line2D([0],[0], color="#f8fafc", linestyle="--", label="Primary possible path"),
        Line2D([0],[0], color="#a78bfa", linestyle=":", label="Alternate scenario"),
        Line2D([0],[0], color="#38bdf8", linestyle=":", label="Support proxy"),
        Line2D([0],[0], color="#f59e0b", linestyle=":", label="Resistance proxy"),
    ]
    ax.legend(handles=legend, loc="upper left", facecolor="#111827",
              edgecolor="#475569", labelcolor="white", fontsize=8)
    fig.text(0.5, 0.015,
             "Educational only | Paths are conditional scenarios, not predictions | XAUS market data may be delayed",
             ha="center", color="#cbd5e1", fontsize=8)
    fig.subplots_adjust(bottom=0.18, right=0.84, top=0.91)

    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight", facecolor=fig.get_facecolor())
    buf.seek(0)
    return buf


# ---------------- TELEGRAM HANDLERS ----------------

HELP = (
    "🥇 XAUUSD GOLD ANALYSIS BOT V4.0\n\n"
    "/final — Complete analysis + chart\n"
    "/chart — Chart with possible price paths\n"
    "/price — Current data price\n"
    "/bias — Market bias\n"
    "/liquidity — Support/resistance proxies\n"
    "/ob — Order Block candidates\n"
    "/fvg — Fair Value Gap candidates\n"
    "/entry — Conditional zone plan\n"
    "/help — Commands\n\n"
    "Symbol: XAU/USD spot reference (XAUS chart data)\n"
    + DISCLAIMER
)


async def get_analysis():
    df = await asyncio.to_thread(download_data)
    if df is None:
        return None
    return await asyncio.to_thread(analyse_market, df)


async def safe_text(update, text):
    msg = update.effective_message
    if msg:
        for start in range(0, len(text), TELEGRAM_LIMIT):
            await msg.reply_text(text[start:start+TELEGRAM_LIMIT])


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
        await safe_text(update, "XAUUSD data abhi nahi mil raha. Kuch dair baad /final dobara try karein.")
        return
    cmd = update.effective_message.text.split()[0].replace("/", "").lower()
    if cmd == "final":
        text = report(a)
    else:
        text = short_report(a, cmd)
    await safe_text(update, text)


async def chart_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if not msg:
        return
    try:
        await msg.chat.send_action(ChatAction.UPLOAD_PHOTO)
        a = await get_analysis()
        if a is None:
            await msg.reply_text("XAUUSD data abhi nahi mil raha. Baad mein try karein.")
            return
        photo = await asyncio.to_thread(build_chart, a)
        await msg.reply_photo(
            photo=photo,
            caption=("XAUUSD H1 — possible primary + alternate paths.\n"
                     "Dashed paths sirf conditional scenarios hain; actual future candles nahi.\n"
                     "Liquidity = support/resistance proxy, actual order book data nahi.")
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
    for name in ["final", "price", "bias", "liquidity", "ob", "fvg", "entry"]:
        app.add_handler(CommandHandler(name, report_handler))
    app.add_error_handler(error_handler)

    log.info("XAUUSD Gold Analysis Bot V4.0 starting")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
