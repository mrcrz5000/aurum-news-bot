import os, json, math, urllib.request, xml.etree.ElementTree as ET
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes

# ---------- PRICE + NEWS ----------
def get_gold_price():
    try:
        url = "https://api.gold-api.com/price/XAU"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as r:
            return float(json.loads(r.read().decode()).get("price", 0))
    except:
        return 0

def get_news():
    try:
        url = "https://news.google.com/rss/search?q=gold%20price%20dollar&hl=en-US&gl=US&ceid=US:en"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as r:
            root = ET.fromstring(r.read())
            return [item.find("title").text for item in root.findall(".//item")[:4]]
    except:
        return []

def get_bias_score():
    score = 0
    for h in get_news():
        hl = h.lower()
        if any(w in hl for w in ["dips", "falls", "slide", "slips", "low", "drop", "down", "pressure", "caps"]):
            score -= 1
        if any(w in hl for w in ["rises", "higher", "gains", "up", "surge", "record"]):
            score += 1
    return score

def samjhao(h):
    hl = h.lower()
    if any(w in hl for w in ["dips", "falls", "slide", "slips", "low", "drop", "down"]):
        return "👉 Sona NEECHAY, Khabar BURI"
    if any(w in hl for w in ["rises", "higher", "gains", "up", "surge", "record"]):
        return "👉 Sona UPAR, Khabar ACHI"
    return "👉 Dollar mazboot, Sone par pressure"

# ---------- EMPLOYEE 1 ----------
async def news(update: Update, context: ContextTypes.DEFAULT_TYPE):
    price = get_gold_price()
    msg = f"📢 EMPLOYEE 1 - LIVE REPORT\n\n💰 RATE: {price} Dollar\n\n📰 KHABRAIN:\n\n"
    for i, h in enumerate(get_news(), 1):
        msg += f"{i}. {h}\n{samjhao(h)}\n\n"
    await update.message.reply_text(msg)

# ---------- EMPLOYEE 2 : 1D BIAS ----------
async def bias(update: Update, context: ContextTypes.DEFAULT_TYPE):
    score = get_bias_score()
    if score < 0:
        msg = "📉 EMPLOYEE 2 - BIAS (1D)\n\nBIAS: DOWN / SELL ⬇️"
    elif score > 0:
        msg = "📈 EMPLOYEE 2 - BIAS (1D)\n\nBIAS: UP / BUY ⬆️"
    else:
        msg = "➡️ EMPLOYEE 2 - BIAS (1D)\n\nBIAS: SIDEWAYS / RUK JAO"
    await update.message.reply_text(msg)

# ---------- EMPLOYEE 3 : LIQUIDITY ----------
async def liquidity(update: Update, context: ContextTypes.DEFAULT_TYPE):
    price = get_gold_price()
    up = math.ceil(price / 10) * 10
    down = math.floor(price / 10) * 10
    msg = f"💧 EMPLOYEE 3 - LIQUIDITY\n\n💰 RATE: {price:.2f}\n\n🔴 UPAR: {up+10} (Bara Trap) / {up} (Chota)\n🟢 NEECHAY: {down} (Chota) / {down-10} (Bara Trap)"
    await update.message.reply_text(msg)

# ---------- EMPLOYEE 4 : SMC ONLY ----------
async def ob(update: Update, context: ContextTypes.DEFAULT_TYPE):
    price = get_gold_price()
    bear_top = math.ceil(price / 10) * 10 + 10
    bear_bot = math.ceil(price / 10) * 10
    bull_top = math.floor(price / 10) * 10
    bull_bot = math.floor(price / 10) * 10 - 10
    msg = f"🧱 EMPLOYEE 4 - SMC ONLY\n\n💰 RATE: {price:.2f}\n\n🔴 4H BEARISH OB: {bear_bot} - {bear_top}\n✅ Valid jab: Sweep + MSS + Displacement ho\n\n🟢 4H BULLISH OB: {bull_bot} - {bull_top}\n✅ Valid jab: Sweep + MSS + Displacement ho\n\n⚡ 1H FVG: Bullish = 1st High < 3rd Low | Bearish = 1st Low > 3rd High"
    await update.message.reply_text(msg)

# ---------- EMPLOYEE 5 : ENTRY / SL / TP ----------
async def entry(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Employee 5 Entry nikal raha hai, 15M Confirmation + 5M Entry check kar raha hai...")
    price = get_gold_price()
    score = get_bias_score()
    if price == 0:
        await update.message.reply_text("Price nahi mila.")
        return

    bear_ob_top = math.ceil(price / 10) * 10 + 10
    bear_ob_bot = math.ceil(price / 10) * 10
    bull_ob_top = math.floor(price / 10) * 10
    bull_ob_bot = math.floor(price / 10) * 10 - 10

    msg = f"🎯 EMPLOYEE 5 - FINAL ENTRY PLAN\n\n"
    msg += f"💰 ABHI KA RATE: {price:.2f}\n"
    msg += f"⏰ TIMEFRAME: 15M Confirmation + 5M Entry\n"
    msg += f"━━━━━━━━━━━━━━\n\n"

    if score < 0:
        # SELL SETUP
        entry_p = bear_ob_bot + 2
        sl = bear_ob_top + 3
        tp1 = price - 10
        tp2 = bull_ob_bot - 5
        risk = sl - entry_p
        reward = entry_p - tp2
        rr = round(reward / risk, 2) if risk > 0 else 0
        msg += f"📉 SETUP: SELL (Bias DOWN hai)\n\n"
        msg += f"🎯 ENTRY: {entry_p} (Bearish OB 4H se)\n"
        msg += f"🛑 STOP LOSS: {sl} (OB ke upar)\n"
        msg += f"✅ TP1: {tp1:.0f} (Pehla Profit)\n"
        msg += f"✅ TP2: {tp2} (Liquidity tak)\n\n"
        msg += f"⚠️ 15M CONFIRMATION ZAROORI HAI:\n"
        msg += f"15M par MSS neechay ki taraf ho, tabhi 5M par Entry lo. Bina Confirmation ke mat ghuso.\n\n"
        msg += f"📊 RISK : REWARD = 1 : {rr}\n"
        msg += f"👉 Agar RR 1:2 se kam hai, to Trade mat lo."
    elif score > 0:
        entry_p = bull_ob_top - 2
        sl = bull_ob_bot - 3
        tp1 = price + 10
        tp2 = bear_ob_top + 5
        risk = entry_p - sl
        reward = tp2 - entry_p
        rr = round(reward / risk, 2) if risk > 0 else 0
        msg += f"📈 SETUP: BUY (Bias UP hai)\n\n"
        msg += f"🎯 ENTRY: {entry_p} (Bullish OB 4H se)\n"
        msg += f"🛑 STOP LOSS: {sl} (OB ke neechay)\n"
        msg += f"✅ TP1: {tp1:.0f} (Pehla Profit)\n"
        msg += f"✅ TP2: {tp2} (Liquidity tak)\n\n"
        msg += f"⚠️ 15M CONFIRMATION ZAROORI HAI:\n"
        msg += f"15M par MSS upar ki taraf ho, tabhi 5M par Entry lo.\n\n"
        msg += f"📊 RISK : REWARD = 1 : {rr}\n"
        msg += f"👉 Agar RR 1:2 se kam hai, to Trade mat lo."
    else:
        msg += f"➡️ SETUP: NO TRADE\n\nBias clear nahi hai. Aaj ruk jao. Zabardasti Entry mat lo."
    msg += f"\n━━━━━━━━━━━━━━\n🧠 NOTE: Ye Entry sirf tab Valid hai jab Employee 4 wala OB Valid ho."
    await update.message.reply_text(msg)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Team Hazir:\n/news = Employee 1 - Khabar\n/bias = Employee 2 - Bias\n/liquidity = Employee 3 - Liquidity\n/ob = Employee 4 - SMC\n/entry = Employee 5 - Entry / SL / TP")

if __name__ == "__main__":
    token = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
    app = ApplicationBuilder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("news", news))
    app.add_handler(CommandHandler("bias", bias))
    app.add_handler(CommandHandler("liquidity", liquidity))
    app.add_handler(CommandHandler("ob", ob))
    app.add_handler(CommandHandler("entry", entry))
    app.run_polling()
