import asyncio
import io
import json
import logging
import os
import time
import urllib.request

import numpy as np
import pandas as pd
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle
from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes

INTERVAL = "1h"
TIMEZONE = "Asia/Karachi"
CACHE_SECONDS = 90
TELEGRAM_LIMIT = 3900

logging.basicConfig(format="%(asctime)s | %(levelname)s | %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("goldbot")
_cache = {"time": 0.0, "df": None}

DISCLAIMER = (
    "⚠️ Taleemi technical analysis only — trading advice nahi.\n"
    "Price paths conditional scenarios hain, guarantee nahi.\n"
    "Data PAXG (Binance) se hai, asal XAUUSD se thora farq ho sakta hai."
)

# ---------------- DATA ----------------
def download_data(force=False):
    now = time.time()
    if not force and _cache["df"] is not None and now - _cache["time"] < CACHE_SECONDS:
        return _cache["df"].copy()
    try:
        url = "https://api.binance.com/api/v3/klines?symbol=PAXGUSDT&interval=1h&limit=1000"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=20) as response:
            data = json.loads(response.read().decode())
        if not data:
            return _cache["df"].copy() if _cache["df"] is not None else None
        rows, times = [], []
        for candle in data:
            times.append(pd.to_datetime(candle[0], unit="ms", utc=True))
            rows.append({
                "Open": float(candle[1]),
                "High": float(candle[2]),
                "Low": float(candle[3]),
                "Close": float(candle[4]),
            })
        df = pd.DataFrame(rows, index=pd.DatetimeIndex(times)).dropna()
        df = df[~df.index.duplicated(keep="last")].sort_index()
        if len(df) < 80:
            return _cache["df"].copy() if _cache["df"] is not None else None
        _cache.update(time=now, df=df.copy())
        log.info("Data mil gaya, candles: %s, price: %s", len(df), df["Close"].iloc[-1])
        return df
    except Exception:
        log.exception("Market data download failed")
        return _cache["df"].copy() if _cache["df"] is not None else None

def time_text(ts):
    try:
        if ts.tzinfo is None:
            ts = ts.tz_localize("UTC")
        return ts.tz_convert(TIMEZONE).strftime("%d %b %Y, %H:%M PKT")
    except Exception:
        return str(ts)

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
    tr = pd.concat([d["High"] - d["Low"], (d["High"] - prev).abs(), (d["Low"] - prev).abs()], axis=1).max(axis=1)
    d["ATR"] = tr.rolling(14).mean()
    d["EMA20"] = close.ewm(span=20, adjust=False).mean()
    d["EMA50"] = close.ewm(span=50, adjust=False).mean()
    d["EMA200"] = close.ewm(span=200, adjust=False).mean()
    return d

def pivot_points(df, left=3, right=3):
    highs, lows = [], []
    h, l = df["High"].to_numpy(), df["Low"].to_numpy()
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

def detect_zones(df):
    d = df.tail(180).reset_index(drop=True)
    zones = []
    atr = add_indicators(df)["ATR"].tail(180).to_numpy()
    for i in range(2, len(d)):
        av = atr[i] if i < len(atr) else np.nan
        if not np.isfinite(av) or av <= 0:
            continue
        if float(d.loc[i, "Low"]) - float(d.loc[i-2, "High"]) > 0.18 * av:
            zones.append({"kind": "FVG", "side": "BULLISH", "low": float(d.loc[i-2, "High"]), "high": float(d.loc[i, "Low"])})
        if float(d.loc[i-2, "Low"]) - float(d.loc[i, "High"]) > 0.18 * av:
            zones.append({"kind": "FVG", "side": "BEARISH", "low": float(d.loc[i, "High"]), "high": float(d.loc[i-2, "Low"])})
    price = float(df["Close"].iloc[-1])
    valid = [z for z in zones if (z["side"] == "BULLISH" and z["low"] < price) or (z["side"] == "BEARISH" and z["high"] > price)]
    valid.sort(key=lambda z: abs(price - (z["low"] + z["high"]) / 2))
    return valid[:6]

def analyse_market(df):
    d = add_indicators(df)
    price = float(d["Close"].iloc[-1])
    atr_v = float(d["ATR"].iloc[-1]) if pd.notna(d["ATR"].iloc[-1]) else price * 0.002
    rsi = float(d["RSI"].iloc[-1]) if pd.notna(d["RSI"].iloc[-1]) else 50.0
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
    if score >= 2:
        bias = "BULLISH"
    elif score == 1:
        bias = "MILD BULLISH"
    elif score <= -2:
        bias = "BEARISH"
    elif score == -1:
        bias = "MILD BEARISH"
    else:
        bias = "SIDEWAYS / UNCLEAR"
    highs, lows = pivot_points(d.tail(180), 3, 3)
    tolerance = max(atr_v * 0.12, price * 0.00035)
    resistance = [x for x in cluster_prices([v for _, v in highs], tolerance) if x["price"] > price]
    support = [x for x in cluster_prices([v for _, v in lows], tolerance) if x["price"] < price]
    resistance.sort(key=lambda x: x["price"])
    support.sort(key=lambda x: -x["price"])
    return {"df": d, "price": price, "atr": atr_v, "rsi": rsi, "bias": bias,
            "reasons": reasons, "support": support[:3], "resistance": resistance[:3],
            "zones": detect_zones(d)}

def make_entry_plan(a):
    p, av = a["price"], a["atr"]
    direction = 1 if "BULLISH" in a["bias"] else -1 if "BEARISH" in a["bias"] else 0
    if direction == 0:
        return None
    matching = [z for z in a["zones"] if z["side"] == ("BULLISH" if direction > 0 else "BEARISH")]
    if not matching:
        return None
    z = min(matching, key=lambda x: abs(p - (x["low"] + x["high"]) / 2))
    entry = (z["low"] + z["high"]) / 2
    stop = z["low"] - 0.35 * av if direction > 0 else z["high"] + 0.35 * av
    risk = abs(entry - stop)
    if risk <= 0:
        return None
    candidates = a["resistance"] if direction > 0 else a["support"]
    targets = [x["price"] for x in candidates if (x["price"] - entry) * direction > risk * 0.5]
    if not targets:
        targets = [entry + direction * 2 * risk]
    targets = sorted(targets, reverse=direction < 0)[:3]
    return {"side": "BUY scenario" if direction > 0 else "SELL scenario", "zone": z,
            "entry": entry, "stop": stop, "risk": risk, "targets": targets}

# ---------------- REPORTS ----------------
def levels_text(items):
    if not items:
        return " Koi qareebi level identify nahi hua."
    return "\n".join(f" • {x['price']:.2f} (touches: {x['touches']})" for x in items)

def zones_text(zones):
    if not zones:
        return " Koi qareebi valid OB/FVG candidate nahi mila."
    return "\n".join(f" • {z['side']} {z['kind']}: {z['low']:.2f} – {z['high']:.2f}" for z in zones)

def report(a):
    plan = make_entry_plan(a)
    lines = [
        "🥇 XAUUSD GOLD ANALYSIS BOT",
        f"Price: {a['price']:.2f} USD",
        f"Timeframe: H1 | Last candle: {time_text(a['df'].index[-1])}",
        f"RSI(14): {a['rsi']:.1f} | ATR(14): {a['atr']:.2f}",
        f"Market Bias: {a['bias']}",
        "", "📌 Bias ki wajah:",
        *[f" • {r}" for r in a["reasons"]],
        "", "💧 Support / possible sell-side liquidity:",
        levels_text(a["support"]),
        "💧 Resistance / possible buy-side liquidity:",
        levels_text(a["resistance"]),
        "", "🧱 OB / FVG candidates:",
        zones_text(a["zones"]),
        "", "🎯 Conditional zone plan (automatic signal nahi):",
    ]
    if plan:
        lines += [f"Side: {plan['side']}",
                  f"Zone: {plan['zone']['low']:.2f} – {plan['zone']['high']:.2f}",
                  f"Reference entry: {plan['entry']:.2f}",
                  f"Invalidation / SL reference: {plan['stop']:.2f}"]
        for i, target in enumerate(plan["targets"], 1):
            rr = abs(target - plan["entry"]) / plan["risk"]
            lines.append(f"TP{i}: {target:.2f} | Approx R:R 1:{rr:.2f}")
    else:
        lines.append("Bias/zone alignment abhi clear nahi; WAIT scenario.")
    lines += ["", DISCLAIMER]
    return "\n".join(lines)

def short_report(a, heading):
    if heading == "price":
        return f"Gold reference price: {a['price']:.2f} USD\nLast H1 candle: {time_text(a['df'].index[-1])}"
    if heading == "bias":
        return f"Bias: {a['bias']}\nRSI: {a['rsi']:.1f}\n" + "\n".join("• " + x for x in a["reasons"])
    if heading == "liquidity":
        return "Support:\n" + levels_text(a["support"]) + "\n\nResistance:\n" + levels_text(a["resistance"])
    if heading == "ob":
        return "OB candidates:\n" + zones_text([z for z in a["zones"] if z["kind"] == "OB"])
    if heading == "fvg":
        return "FVG candidates:\n" + zones_text([z for z in a["zones"] if z["kind"] == "FVG"])
    if heading == "entry":
        p = make_entry_plan(a)
        if not p:
            return "Abhi aligned conditional entry zone nahi mili. WAIT.\n" + DISCLAIMER
        return (f"{p['side']}\nZone: {p['zone']['low']:.2f} – {p['zone']['high']:.2f}\n"
                f"Reference entry: {p['entry']:.2f}\nSL reference: {p['stop']:.2f}\n"
                + "\n".join(f"TP{i}: {v:.2f}" for i, v in enumerate(p["targets"], 1))
                + "\nConfirmation zaroori hai.\n" + DISCLAIMER)
    return report(a)

# ---------------- CHART ----------------
def build_chart(a, bars=110):
    d = a["df"].tail(bars)
    n = len(d)
    o, h, l, c = [d[k].to_numpy() for k in ["Open", "High", "Low", "Close"]]
    fig = Figure(figsize=(15, 9), dpi=150, facecolor="#0b1020")
    ax = fig.add_subplot(111)
    ax.set_facecolor("#111827")
    ax.tick_params(colors="#e5e7eb", labelsize=8)
    ax.grid(True, color="#334155", alpha=0.45, linewidth=0.7)
    for i in range(n):
        color = "#22c55e" if c[i] >= o[i] else "#ef4444"
        ax.vlines(i, l[i], h[i], color=color, linewidth=0.9)
        bottom = min(o[i], c[i])
        height = max(abs(c[i] - o[i]), a["atr"] * 0.008)
        ax.add_patch(Rectangle((i - 0.31, bottom), 0.62, height, facecolor=color, edgecolor=color))
    ax.plot(d["EMA20"].to_numpy(), color="#38bdf8", linewidth=1.2, label="EMA20")
    ax.plot(d["EMA50"].to_numpy(), color="#f59e0b", linewidth=1.2, label="EMA50")
    ax.axhline(a["price"], color="white", linestyle=":", linewidth=1.2)
    for lv in a["support"]:
        ax.axhline(lv["price"], color="#38bdf8", linestyle=":", alpha=0.8)
    for lv in a["resistance"]:
        ax.axhline(lv["price"], color="#f59e0b", linestyle=":", alpha=0.8)
    ax.set_title(f"Gold | H1 | {a['bias']} | Price {a['price']:.2f}", color="white", fontsize=13)
    ax.legend(loc="upper left", facecolor="#111827", labelcolor="white", fontsize=8)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", bbox_inches="tight", facecolor=fig.get_facecolor())
    buf.seek(0)
    return buf

# ---------------- TELEGRAM ----------------
HELP = (
    "🥇 GOLD ANALYSIS BOT\n\n"
    "/final — Complete analysis\n"
    "/chart — Chart\n"
    "/price — Current price\n"
    "/bias — Market bias\n"
    "/liquidity — Support/resistance\n"
    "/ob — Order Block candidates\n"
    "/fvg — Fair Value Gap candidates\n"
    "/entry — Conditional zone plan\n"
    "/help — Commands\n\n" + DISCLAIMER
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
            await msg.reply_text(text[start:start + TELEGRAM_LIMIT])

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
        await safe_text(update, "Gold data abhi nahi mil raha. Kuch dair baad dobara try karein.")
        return
    cmd = msg.text.split()[0].replace("/", "").split("@")[0].lower()
    await safe_text(update, report(a) if cmd == "final" else short_report(a, cmd))

async def chart_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if not msg:
        return
    try:
        await msg.chat.send_action(ChatAction.UPLOAD_PHOTO)
        a = await get_analysis()
        if a is None:
            await msg.reply_text("Gold data abhi nahi mil raha. Baad mein try karein.")
            return
        photo = await asyncio.to_thread(build_chart, a)
        await msg.reply_photo(photo=photo, caption=f"Gold H1 | {a['bias']} | {a['price']:.2f}\n" + DISCLAIMER)
    except Exception:
        log.exception("Chart command failed")
        await msg.reply_text("Chart banane mein masla aaya. Dobara try karein.")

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
    log.info("Gold Analysis Bot starting")
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
