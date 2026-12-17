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

# ---------- EMPLOYEE 2 ----------
async def bias(update: Update, context: ContextTypes.DEFAULT_TYPE):
    score = get_bias_score()
    if score < 0:
        msg = "📉 EMPLOYEE 2 - BIAS (1D): DOWN / SELL ⬇️"
    elif score > 0:
        msg = "📈 EMPLOYEE 2 - BIAS (1D): UP / BUY ⬆️"
    else:
        msg = "➡️ EMPLOYEE 2 - BIAS (1D): SIDEWAYS / RUK JAO"
    await update.message.reply_text(msg)

# ---------- EMPLOYEE 3 ----------
async def liquidity(update: Update, context: ContextTypes.DEFAULT_TYPE):
    price = get_gold_price()
    up = math.ceil(price / 10) * 10
    down = math.floor(price / 10) * 10
    msg = f"💧 EMPLOYEE 3 - LIQUIDITY\n\n💰 RATE: {price:.2f}\n\n🔴 UPAR: {up+10} (Bara) / {up} (Chota)\n🟢 NEECHAY: {down} (Chota) / {down-10} (Bara)"
    await update.message.reply_text(msg)

# ---------- EMPLOYEE 4 ----------
async def ob(update: Update, context: ContextTypes.DEFAULT_TYPE):
    price = get_gold_price()
    bear_top = math.ceil(price / 10) * 10 + 10
    bear_bot = math.ceil(price / 10) * 10
    bull_top = math.floor(price / 10) * 10
    bull_bot = math.floor(price / 10) * 10 - 10
    msg = f"🧱 EMPLOYEE 4 - SMC ONLY\n\n💰 RATE: {price:.2f}\n\n🔴 4H BEARISH OB: {bear_bot} - {bear_top}\n✅ Valid jab: Sweep + MSS + Displacement\n\n🟢 4H BULLISH OB: {bull_bot} - {bull_top}\n✅ Valid jab: Sweep + MSS + Displacement\n\n⚡ 1H FVG: Bullish = 1st High < 3rd Low | Bearish = 1st Low > 3rd High"
    await update.message.reply_text(msg)

# ---------- EMPLOYEE 5 ----------
async def entry(update: Update, context: ContextTypes.DEFAULT_TYPE):
    price = get_gold_price()
    score = get_bias_score()
    bear_top = math.ceil(price / 10) * 10 + 10
    bear_bot = math.ceil(price / 10) * 10
    bull_top = math.floor(price / 10) * 10
    bull_bot = math.floor(price / 10) * 10 - 10
    msg = f"🎯 EMPLOYEE 5 - ENTRY PLAN\n\n💰 RATE: {price:.2f}\n\n"
    if score < 0:
        entry_p = bear_bot + 2
        sl = bear_top + 3
        tp1 = price - 10
        tp2 = bull_bot - 5
        msg += f"SETUP: SELL\nENTRY: {entry_p} | SL: {sl} | TP1: {tp1:.0f} | TP2: {tp2}"
    elif score > 0:
        entry_p = bull_top - 2
        sl = bull_bot - 3
        tp1 = price + 10
        tp2 = bear_top + 5
        msg += f"SETUP: BUY\nENTRY: {entry_p} | SL: {sl} | TP1: {tp1:.0f} | TP2: {tp2}"
    else:
        msg += "SETUP: NO TRADE - Bias clear nahi"
    await update.message.reply_text(msg)

# ---------- EMPLOYEE 6 : MANAGER / RISK ----------
async def final(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Manager sab ki report check kar raha hai...")
    price = get_gold_price()
    score = get_bias_score()
    bear_top = math.ceil(price / 10) * 10 + 10
    bear_bot = math.ceil(price / 10) * 10
    bull_top = math.floor(price / 10) * 10
    bull_bot = math.floor(price / 10) * 10 - 10

    # Account maan lo 1000 Dollar hai, Risk 1% = 10 Dollar
    account = 1000
    risk_dollar = 10

    msg = f"👑 EMPLOYEE 6 - MANAGER FINAL DECISION\n\n"
    msg += f"💰 RATE: {price:.2f}\n"
    msg += f"━━━━━━━━━━━━━━\n\n"
    msg += f"📋 SAB KI REPORT:\n"
    msg += f"1. Khabar: {'Bearish' if score < 0 else 'Bullish' if score > 0 else 'Neutral'}\n"
    msg += f"2. Bias: {'DOWN' if score < 0 else 'UP' if score > 0 else 'SIDEWAYS'}\n"
    msg += f"3. Liquidity: Upar {bear_top} / Nechay {bull_bot}\n"
    msg += f"4. OB: Bearish {bear_bot}-{bear_top} / Bullish {bull_bot}-{bull_top}\n\n"

    if score < 0:
        entry_p = bear_bot + 2
        sl = bear_top + 3
        tp2 = bull_bot - 5
        sl_dist = sl - entry_p
        lot = round(risk_dollar / (sl_dist * 100), 3) if sl_dist > 0 else 0
        rr = round((entry_p - tp2) / sl_dist, 2) if sl_dist > 0 else 0
        if rr >= 1.5:
            msg += f"✅ FINAL: TRADE LO - SELL\n\n"
            msg += f"🎯 ENTRY: {entry_p}\n🛑 SL: {sl}\n✅ TP2: {tp2}\n\n"
            msg += f"📊 RISK : REWARD = 1 : {rr}\n"
            msg += f"💰 RISK: Sirf 1% = 10 Dollar (1000 wale account par)\n"
            msg += f"📦 LOT SIZE: {lot} (Is se zyada mat lagana)\n\n"
            msg += f"⚠️ RULE: Agar SL hit ho gaya to aaj 2nd Trade mat karna."
        else:
            msg += f"❌ FINAL: NO TRADE\nWajah: RR 1:{rr} hai, 1:1.5 se kam hai. Achi Trade nahi hai."
    elif score > 0:
        entry_p = bull_top - 2
        sl = bull_bot - 3
        tp2 = bear_top + 5
        sl_dist = entry_p - sl
        lot = round(risk_dollar / (sl_dist * 100), 3) if sl_dist > 0 else 0
        rr = round((tp2 - entry_p) / sl_dist, 2) if sl_dist > 0 else 0
        if rr >= 1.5:
            msg += f"✅ FINAL: TRADE LO - BUY\n\n"
            msg += f"🎯 ENTRY: {entry_p}\n🛑 SL: {sl}\n✅ TP2: {tp2}\n\n"
            msg += f"📊 RISK : REWARD = 1 : {rr}\n"
            msg += f"💰 RISK: Sirf 1% = 10 Dollar\n"
            msg += f"📦 LOT SIZE: {lot}\n\n"
            msg += f"⚠️ RULE: Agar SL hit ho gaya to aaj 2nd Trade mat karna."
        else:
            msg += f"❌ FINAL: NO TRADE\nWajah: RR 1:{rr} hai, kam hai."
    else:
        msg += f"❌ FINAL: NO TRADE - RUK JAO\n\n"
        msg += f"Wajah: Bias Neutral hai, koi clear Setup nahi.\n"
        msg += f"Boss, aaj paisa bachana hi profit hai. Kal phir dekhenge."

    msg += f"\n━━━━━━━━━━━━━━\n👑 Manager ka hukum akhri hai."
    await update.message.reply_text(msg)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("POORI TEAM HAZIR HAI:\n/news = 1 - Khabar\n/bias = 2 - Bias\n/liquidity = 3 - Liquidity\n/ob = 4 - SMC\n/entry = 5 - Entry\n/final = 6 - Manager Final")

if __name__ == "__main__":
    token = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
    app = ApplicationBuilder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("news", news))
    app.add_handler(CommandHandler("bias", bias))
    app.add_handler(CommandHandler("liquidity", liquidity))
    app.add_handler(CommandHandler("ob", ob))
    app.add_handler(CommandHandler("entry", entry))
    app.add_handler(CommandHandler("final", final))
    app.run_polling()
