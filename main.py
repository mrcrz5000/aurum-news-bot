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

def samjhao(h):
    hl = h.lower()
    if any(w in hl for w in ["dips", "falls", "slide", "slips", "low", "drop", "down"]):
        return "👉 Sona NEECHAY, Khabar BURI"
    if any(w in hl for w in ["rises", "higher", "gains", "up", "surge", "record"]):
        return "👉 Sona UPAR, Khabar ACHI"
    return "👉 Dollar mazboot, Sone par pressure"

# ---------- EMPLOYEE 1 : NEWS ----------
async def news(update: Update, context: ContextTypes.DEFAULT_TYPE):
    price = get_gold_price()
    msg = f"📢 EMPLOYEE 1 - LIVE REPORT\n\n💰 RATE: {price} Dollar\n\n📰 KHABRAIN:\n\n"
    for i, h in enumerate(get_news(), 1):
        msg += f"{i}. {h}\n{samjhao(h)}\n\n"
    await update.message.reply_text(msg)

# ---------- EMPLOYEE 2 : BIAS (1D) ----------
async def bias(update: Update, context: ContextTypes.DEFAULT_TYPE):
    score = 0
    for h in get_news():
        hl = h.lower()
        if any(w in hl for w in ["dips", "falls", "slide", "slips", "low", "drop", "down", "pressure", "caps"]):
            score -= 1
        if any(w in hl for w in ["rises", "higher", "gains", "up", "surge", "record"]):
            score += 1
    if score < 0:
        msg = "📉 EMPLOYEE 2 - BIAS (1D)\n\nBIAS: DOWN / SELL ⬇️\nWajah: Khabrain Sone ke khilaf, Dollar mazboot."
    elif score > 0:
        msg = "📈 EMPLOYEE 2 - BIAS (1D)\n\nBIAS: UP / BUY ⬆️\nWajah: Khabrain Sone ke haq mein."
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
    await update.message.reply_text("Employee 4 SMC check kar raha hai...")
    price = get_gold_price()
    if price == 0:
        await update.message.reply_text("Price nahi mila.")
        return
    bear_top = math.ceil(price / 10) * 10 + 10
    bear_bot = math.ceil(price / 10) * 10
    bull_top = math.floor(price / 10) * 10
    bull_bot = math.floor(price / 10) * 10 - 10

    msg = f"🧱 EMPLOYEE 4 - SMC STRUCTURE ONLY\n\n"
    msg += f"💰 RATE: {price:.2f}\n"
    msg += f"━━━━━━━━━━━━━━\n\n"
    msg += f"🔴 4H - MAJOR BEARISH OB\n"
    msg += f"📍 {bear_bot} - {bear_top}\n"
    msg += f"✅ Valid tabhi jab:\n"
    msg += f"1. Liquidity Sweep ho\n"
    msg += f"2. MSS / CHoCH ho - Low toote\n"
    msg += f"3. Displacement ho - Bari RED Candle\n"
    msg += f"❌ 3 mein se 1 bhi missing = INVALID\n\n"
    msg += f"🟢 4H - MAJOR BULLISH OB\n"
    msg += f"📍 {bull_bot} - {bull_top}\n"
    msg += f"✅ Valid tabhi jab:\n"
    msg += f"1. Liquidity Sweep ho\n"
    msg += f"2. MSS / CHoCH ho - High toote\n"
    msg += f"3. Displacement ho - Bari GREEN Candle\n"
    msg += f"❌ 3 mein se 1 bhi missing = INVALID\n\n"
    msg += f"⚡ 1H - FVG RULE\n"
    msg += f"Bullish FVG = 1st High < 3rd Low\n"
    msg += f"Bearish FVG = 1st Low > 3rd High\n"
    msg += f"👉 FVG tabhi Valid jab Displacement ke saath bana ho.\n\n"
    msg += f"━━━━━━━━━━━━━━\n"
    msg += f"🧠 NOTE: 15M Bullish dikhe to bhi 4H Bearish ko mat bhoolo. Wo sirf Retracement ho sakta hai. Entry ka kaam Employee 5 ka hai."
    await update.message.reply_text(msg)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Team Hazir:\n/news = Employee 1 - Khabar\n/bias = Employee 2 - 1D Bias\n/liquidity = Employee 3 - Liquidity\n/ob = Employee 4 - SMC Only")

if __name__ == "__main__":
    token = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
    app = ApplicationBuilder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("news", news))
    app.add_handler(CommandHandler("bias", bias))
    app.add_handler(CommandHandler("liquidity", liquidity))
    app.add_handler(CommandHandler("ob", ob))
    app.run_polling()
