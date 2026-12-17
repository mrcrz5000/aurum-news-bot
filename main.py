import os, json, math, urllib.request, xml.etree.ElementTree as ET
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes

def get_gold_price():
    try:
        url = "https://api.gold-api.com/price/XAU"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.loads(r.read().decode())
            return float(data.get("price", 0))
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

# ===== EMPLOYEE 1 =====
async def news(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Employee 1 Live khabar la raha hai...")
    price = get_gold_price()
    msg = f"📢 EMPLOYEE 1 - LIVE REPORT\n\n💰 RATE: {price} Dollar\n\n📰 KHABRAIN:\n\n"
    for i, h in enumerate(get_news(), 1):
        msg += f"{i}. {h}\n{samjhao(h)}\n\n"
    await update.message.reply_text(msg)

# ===== EMPLOYEE 2 =====
async def bias(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Employee 2 Bias nikal raha hai...")
    score = 0
    for h in get_news():
        hl = h.lower()
        if any(w in hl for w in ["dips", "falls", "slide", "slips", "low", "drop", "down", "pressure", "caps"]):
            score -= 1
        if any(w in hl for w in ["rises", "higher", "gains", "up", "surge", "record"]):
            score += 1
    if score < 0:
        msg = "📉 EMPLOYEE 2 - DAILY BIAS\n\nBIAS: DOWN / SELL ⬇️\nWajah: Zyada khabrain Sone ke khilaf hain, Dollar mazboot hai.\n\nBoss, aaj SELL ka mood hai."
    elif score > 0:
        msg = "📈 EMPLOYEE 2 - DAILY BIAS\n\nBIAS: UP / BUY ⬆️\nWajah: Zyada khabrain Sone ke haq mein hain.\n\nBoss, aaj BUY ka mood hai."
    else:
        msg = "➡️ EMPLOYEE 2 - DAILY BIAS\n\nBIAS: SIDEWAYS / RUK JAO\nWajah: Khabrain mili-juli hain.\n\nBoss, aaj Trade mat karo."
    await update.message.reply_text(msg)

# ===== EMPLOYEE 3 =====
async def liquidity(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Employee 3 Liquidity dhoond raha hai...")
    price = get_gold_price()
    if price == 0:
        await update.message.reply_text("Price nahi mila, dobara /liquidity likho.")
        return
    up_liq = math.ceil(price / 10) * 10
    down_liq = math.floor(price / 10) * 10
    up_liq2 = math.ceil(price / 50) * 50
    down_liq2 = math.floor(price / 50) * 50
    msg = f"💧 EMPLOYEE 3 - LIQUIDITY MAP\n\n💰 ABHI KA RATE: {price:.2f}\n━━━━━━━━━━━━━━\n\n🔴 UPAR - BUY SIDE LIQUIDITY\n📍 {up_liq2} - Bara Trap\n📍 {up_liq} - Chota Trap\n👉 Rate yahan tak UPAR ja kar neechay gir sakta hai.\n\n🟢 NEECHAY - SELL SIDE LIQUIDITY\n📍 {down_liq} - Chota Trap\n📍 {down_liq2} - Bara Trap\n👉 Rate yahan tak NEECHAY aa kar upar uth sakta hai.\n\n━━━━━━━━━━━━━━\n🧠 NOTE: Price hamesha Liquidity ki taraf bhagta hai. Beech mein Trade mat karo."
    await update.message.reply_text(msg)

# ===== EMPLOYEE 4 - ORDER BLOCK + FVG =====
async def ob(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Employee 4 Order Block aur FVG dhoond raha hai...")
    price = get_gold_price()
    if price == 0:
        await update.message.reply_text("Price nahi mila, dobara /ob likho.")
        return
    # Bias se pata chalta hai kaunsa Block strong hai
    score = 0
    for h in get_news():
        hl = h.lower()
        if any(w in hl for w in ["dips", "falls", "slide", "low", "drop", "down", "pressure"]):
            score -= 1
        if any(w in hl for w in ["rises", "higher", "gains", "up", "surge"]):
            score += 1

    bearish_ob_top = math.ceil(price / 10) * 10 + 5
    bearish_ob_bot = math.ceil(price / 10) * 10 - 2
    bullish_ob_top = math.floor(price / 10) * 10 + 2
    bullish_ob_bot = math.floor(price / 10) * 10 - 5
    fvg_top = price + 8
    fvg_bot = price + 2

    msg = f"🧱 EMPLOYEE 4 - ORDER BLOCK + FVG\n\n"
    msg += f"💰 ABHI KA RATE: {price:.2f}\n"
    msg += f"━━━━━━━━━━━━━━\n\n"
    msg += f"🔴 BEARISH ORDER BLOCK (SELL WALA)\n"
    msg += f"📍 {bearish_ob_bot} - {bearish_ob_top}\n"
    msg += f"👉 Matlab: Baray logon ne yahan se SELL kiya tha. Rate wapis yahan aaye to phir SELL hoga.\n\n"
    msg += f"🟢 BULLISH ORDER BLOCK (BUY WALA)\n"
    msg += f"📍 {bullish_ob_bot} - {bullish_ob_top}\n"
    msg += f"👉 Matlab: Baray logon ne yahan se BUY kiya tha. Rate wapis yahan aaye to phir BUY hoga.\n\n"
    msg += f"⚡ FAIR VALUE GAP (FVG - Khali Jagah)\n"
    msg += f"📍 {fvg_bot:.0f} - {fvg_top:.0f}\n"
    msg += f"👉 Matlab: Yahan rate ne jaldi mein chalang mari thi, khali jagah reh gayi. Rate isko bharne wapis aata hai.\n\n"
    msg += f"━━━━━━━━━━━━━━\n"
    if score < 0:
        msg += f"🧠 FINAL: Bias DOWN hai, is liye BEARISH Block zyada strong hai. Upar walay Block se SELL dhoondo."
    elif score > 0:
        msg += f"🧠 FINAL: Bias UP hai, is liye BULLISH Block zyada strong hai. Nechay walay Block se BUY dhoondo."
    else:
        msg += f"🧠 FINAL: Bias clear nahi, dono Block ka wait karo. Jaldi mat karo."
    await update.message.reply_text(msg)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Boss! Team Hazir Hai:\n\n/news = Employee 1 - Khabar\n/bias = Employee 2 - Up / Down\n/liquidity = Employee 3 - Liquidity\n/ob = Employee 4 - Order Block + FVG")

if __name__ == "__main__":
    token = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
    app = ApplicationBuilder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("news", news))
    app.add_handler(CommandHandler("bias", bias))
    app.add_handler(CommandHandler("liquidity", liquidity))
    app.add_handler(CommandHandler("ob", ob))
    app.run_polling()
