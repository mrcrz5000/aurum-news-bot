import os
import json
import math
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET

import pandas as pd

from telegram import Update
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    ContextTypes
)

# ==========================================
# GOLD ANALYSIS BOT V2.0
# Educational market analysis
# ==========================================

SYMBOL = "XAUUSD"  # BiQuote market symbol
NEWS_URL = (
    "https://news.google.com/rss/search?q="
    "gold+OR+USD+OR+Federal+Reserve"
    "&hl=en-US&gl=US&ceid=US:en"
)

# ---------- MARKET DATA ----------

def get_data(interval="1h", period="30d"):
    """Fetch XAUUSD candles from the public BiQuote OHLC endpoint (no API key)."""
    try:
        # BiQuote supports 1h and 1d candles used by this bot.
        # Its documented rolling window is up to 168 hourly / 500 daily bars.
        if interval in ("1d", "1D", "day", "daily"):
            api_interval = "1d"
            limit = 500 if "6mo" in str(period).lower() else 180
        elif interval in ("1h", "60m", "60min"):
            api_interval = "1h"
            limit = 168
        else:
            raise ValueError(f"Unsupported candle interval: {interval}")

        url = (
            "https://biquote.io/api/"
            + urllib.parse.quote("XAUUSD", safe="")
            + "/ohlc?"
            + urllib.parse.urlencode({"interval": api_interval, "limit": limit})
        )
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
        )

        with urllib.request.urlopen(req, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))

        bars = payload.get("bars", []) if isinstance(payload, dict) else []
        if not bars:
            print("Market data error: BiQuote returned no XAUUSD candles.")
            return None

        df = pd.DataFrame(bars)
        required = {"openTime", "open", "high", "low", "close"}
        if not required.issubset(df.columns):
            print("Market data error: unexpected BiQuote candle format.")
            return None

        # Ignore the still-forming candle so technical zones use completed bars.
        if "isOpen" in df.columns:
            df = df[df["isOpen"] != True]

        df["openTime"] = pd.to_datetime(df["openTime"], utc=True, errors="coerce")
        df = df.dropna(subset=["openTime", "open", "high", "low", "close"])
        df = df.set_index("openTime").sort_index()
        df = df.rename(columns={
            "open": "Open",
            "high": "High",
            "low": "Low",
            "close": "Close"
        })

        for column in ("Open", "High", "Low", "Close"):
            df[column] = pd.to_numeric(df[column], errors="coerce")

        df = df[["Open", "High", "Low", "Close"]].dropna()
        if df.empty:
            print("Market data error: no valid completed XAUUSD candles.")
            return None

        return df

    except Exception as e:
        print("Market data error (BiQuote):", repr(e))
        return None


def get_price():
    df = get_data("1h", "5d")
    if df is None:
        return None
    return float(df["Close"].iloc[-1])


# ---------- EMPLOYEE 1: NEWS ----------

def get_news():
    try:
        req = urllib.request.Request(
            NEWS_URL,
            headers={"User-Agent": "Mozilla/5.0"}
        )

        with urllib.request.urlopen(req, timeout=10) as r:
            root = ET.fromstring(r.read())

        results = []

        for item in root.findall(".//item")[:6]:
            title = item.findtext("title")
            if title:
                results.append(title)

        return results

    except Exception as e:
        print("News error:", e)
        return []


def news_analysis():
    headlines = get_news()

    bearish_words = [
        "gold falls", "gold drops", "gold declines",
        "dollar rises", "dollar gains",
        "yields rise", "gold slides"
    ]

    bullish_words = [
        "gold rises", "gold gains", "gold jumps",
        "dollar falls", "dollar weakens",
        "yields fall", "gold surges"
    ]

    score = 0

    for headline in headlines:
        h = headline.lower()

        if any(w in h for w in bearish_words):
            score -= 1

        if any(w in h for w in bullish_words):
            score += 1

    if score < 0:
        direction = "BEARISH"
    elif score > 0:
        direction = "BULLISH"
    else:
        direction = "NEUTRAL / UNCLEAR"

    return direction, headlines


# ---------- EMPLOYEE 2: MARKET BIAS ----------

def get_bias():
    daily = get_data("1d", "6mo")
    four_h = get_data("1h", "30d")

    if daily is None or four_h is None:
        return "DATA UNAVAILABLE"

    if len(daily) < 21 or len(four_h) < 30:
        return "INSUFFICIENT DATA"

    daily_ma = daily["Close"].rolling(20).mean().iloc[-1]
    daily_price = daily["Close"].iloc[-1]

    recent_high = four_h["High"].tail(20).max()
    recent_low = four_h["Low"].tail(20).min()
    current = four_h["Close"].iloc[-1]

    if daily_price > daily_ma and current > recent_high * 0.998:
        return "BULLISH"

    if daily_price < daily_ma and current < recent_low * 1.002:
        return "BEARISH"

    if daily_price > daily_ma:
        return "MILD BULLISH"

    if daily_price < daily_ma:
        return "MILD BEARISH"

    return "SIDEWAYS"


# ---------- EMPLOYEE 3: LIQUIDITY ----------

def find_swings(df, window=3):
    highs = []
    lows = []

    for i in range(window, len(df) - window):
        high = df["High"].iloc[i]
        low = df["Low"].iloc[i]

        if high >= df["High"].iloc[
            i-window:i+window+1
        ].max():
            highs.append(float(high))

        if low <= df["Low"].iloc[
            i-window:i+window+1
        ].min():
            lows.append(float(low))

    return highs, lows


def liquidity_analysis():
    df = get_data("1h", "30d")

    if df is None or len(df) < 20:
        return "Liquidity data unavailable"

    highs, lows = find_swings(df)

    price = float(df["Close"].iloc[-1])

    upper = [x for x in highs if x > price]
    lower = [x for x in lows if x < price]

    upper = sorted(upper)[:3]
    lower = sorted(lower, reverse=True)[:3]

    return (
        "BUY-SIDE LIQUIDITY:\n"
        + (", ".join(f"{x:.2f}" for x in upper) or "Not identified")
        + "\n\nSELL-SIDE LIQUIDITY:\n"
        + (", ".join(f"{x:.2f}" for x in lower) or "Not identified")
    )


# ---------- EMPLOYEE 4: ORDER BLOCKS ----------

def find_order_blocks(df):
    blocks = []

    if df is None or len(df) < 30:
        return blocks

    for i in range(5, len(df)-1):

        candle = df.iloc[i]
        future = df.iloc[i+1]

        body = abs(candle["Close"] - candle["Open"])

        if body == 0:
            continue

        # Candidate bullish OB:
        # Last bearish candle before bullish displacement

        if candle["Close"] < candle["Open"]:

            move = future["Close"] - candle["High"]

            if move > body * 1.5:
                blocks.append({
                    "type": "BULLISH",
                    "low": float(candle["Low"]),
                    "high": float(candle["Open"])
                })

        # Candidate bearish OB:
        # Last bullish candle before bearish displacement

        if candle["Close"] > candle["Open"]:

            move = candle["Low"] - future["Close"]

            if move > body * 1.5:
                blocks.append({
                    "type": "BEARISH",
                    "low": float(candle["Open"]),
                    "high": float(candle["High"])
                })

    return blocks[-6:]


def order_block_analysis():
    df = get_data("1h", "30d")

    if df is None:
        return "OB data unavailable"

    blocks = find_order_blocks(df)

    if not blocks:
        return "No candidate OB identified."

    msg = ""

    for b in blocks:
        msg += (
            f"\n{b['type']} OB CANDIDATE\n"
            f"Zone: {b['low']:.2f} - {b['high']:.2f}\n"
        )

    return msg


# ---------- EMPLOYEE 4: FAIR VALUE GAP ----------

def find_fvg(df):
    results = []

    if df is None or len(df) < 3:
        return results

    for i in range(2, len(df)):

        first = df.iloc[i-2]
        third = df.iloc[i]

        # Bullish FVG
        if first["High"] < third["Low"]:
            results.append({
                "type": "BULLISH",
                "low": float(first["High"]),
                "high": float(third["Low"])
            })

        # Bearish FVG
        elif first["Low"] > third["High"]:
            results.append({
                "type": "BEARISH",
                "low": float(third["High"]),
                "high": float(first["Low"])
            })

    return results[-5:]


def fvg_analysis():
    df = get_data("1h", "30d")

    if df is None:
        return "FVG data unavailable"

    gaps = find_fvg(df)

    if not gaps:
        return "No FVG identified."

    msg = ""

    for gap in gaps:
        msg += (
            f"\n{gap['type']} FVG\n"
            f"Zone: {gap['low']:.2f} - {gap['high']:.2f}\n"
        )

    return msg


# ---------- EMPLOYEE 5: ANALYSIS ----------

def technical_analysis():
    price = get_price()
    bias = get_bias()

    if price is None:
        return "Market data unavailable."

    msg = (
        "EMPLOYEE 5 - TECHNICAL ANALYSIS\n\n"
        f"Current Price: {price:.2f}\n"
        f"Market Bias: {bias}\n\n"
        "ORDER BLOCKS:\n"
        f"{order_block_analysis()}\n"
        "FAIR VALUE GAPS:\n"
        f"{fvg_analysis()}\n"
        "LIQUIDITY:\n"
        f"{liquidity_analysis()}\n\n"
        "Note: Zones are candidates, not confirmed institutional orders."
    )

    return msg


# ---------- EMPLOYEE 6: MANAGER ----------

def final_analysis():
    price = get_price()
    bias = get_bias()
    news_direction, headlines = news_analysis()

    if price is None:
        return "Market price unavailable. Analysis stopped."

    msg = (
        "👑 MANAGER FINAL REPORT\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        f"💰 GOLD RATE: {price:.2f}\n\n"
        f"📰 NEWS SENTIMENT: {news_direction}\n"
        f"📊 MARKET BIAS: {bias}\n\n"
        "💧 LIQUIDITY:\n"
        f"{liquidity_analysis()}\n\n"
        "🧱 ORDER BLOCKS:\n"
        f"{order_block_analysis()}\n\n"
        "⚡ FAIR VALUE GAPS:\n"
        f"{fvg_analysis()}\n\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "FINAL ASSESSMENT:\n"
    )

    if "BULLISH" in bias:
        msg += "Bullish market conditions detected.\n"
    elif "BEARISH" in bias:
        msg += "Bearish market conditions detected.\n"
    else:
        msg += "No clear directional bias detected.\n"

    if news_direction == "NEUTRAL / UNCLEAR":
        msg += "News sentiment is inconclusive.\n"

    msg += (
        "\n⚠️ No automatic BUY/SELL instruction.\n"
        "⚠️ News keyword sentiment is not verified fundamental analysis.\n"
        "⚠️ Validate all zones using the chart and candle data.\n"
        "⚠️ Data may be delayed or incomplete."
    )

    return msg


# ---------- TELEGRAM COMMANDS ----------

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🥇 GOLD ANALYSIS BOT V2.0\n\n"
        "/news - News Analysis\n"
        "/bias - Daily Market Bias\n"
        "/liquidity - Liquidity Levels\n"
        "/ob - Order Blocks\n"
        "/fvg - Fair Value Gaps\n"
        "/entry - Technical Analysis\n"
        "/final - Manager Report"
    )


async def news(update: Update, context: ContextTypes.DEFAULT_TYPE):
    direction, headlines = news_analysis()

    msg = f"📰 NEWS REPORT\n\nSentiment: {direction}\n\n"

    for i, h in enumerate(headlines, 1):
        msg += f"{i}. {h}\n\n"

    await update.message.reply_text(
        msg if headlines else "News unavailable."
    )


async def bias(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        f"📊 MARKET BIAS\n\n{get_bias()}"
    )


async def liquidity(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        f"💧 LIQUIDITY REPORT\n\n{liquidity_analysis()}"
    )


async def ob(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        f"🧱 ORDER BLOCK REPORT\n\n{order_block_analysis()}"
    )


async def fvg(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        f"⚡ FVG REPORT\n\n{fvg_analysis()}"
    )


async def entry(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(technical_analysis())


async def final(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(final_analysis())


# ---------- BOT START ----------

if __name__ == "__main__":

    token = (
        os.getenv("BOT_TOKEN")
        or os.getenv("TELEGRAM_BOT_TOKEN")
    )

    if not token:
        raise ValueError("BOT_TOKEN environment variable missing.")

    app = ApplicationBuilder().token(token).build()

    commands = [
        ("start", start),
        ("news", news),
        ("bias", bias),
        ("liquidity", liquidity),
        ("ob", ob),
        ("fvg", fvg),
        ("entry", entry),
        ("final", final),
    ]

    for command, handler in commands:
        app.add_handler(CommandHandler(command, handler))

    print("Gold Analysis Bot V2.0 Started!")

    app.run_polling()
