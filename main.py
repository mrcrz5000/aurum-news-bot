import os, json, urllib.request, xml.etree.ElementTree as ET
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes

def get_gold_price():
    try:
        url = "https://api.gold-api.com/price/XAU"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.loads(r.read().decode())
            return data.get("price", 0)
    except:
        return 0

def get_news():
    try:
        url = "https://news.google.com/rss/search?q=gold%20price%20dollar&hl=en-US&gl=US&ceid=US:en"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as r:
            root = ET.fromstring(r.read())
            out = []
            for item in root.findall(".//item")[:4]:
                out.append(item.find("title").text)
            return out
    except:
        return []

def samjhao(headline):
    h = headline.lower()
    if any(w in h for w in ["dips", "falls", "slide", "slips", "low", "drop", "down"]):
        return "👉 Matlab: Sona NEECHAY gaya, Khabar BURI hai"
    if any(w in h for w in ["rises", "higher", "gains", "up", "surge", "record"]):
        return "👉 Matlab: Sona UPAR gaya, Khabar ACHI hai"
    return "👉 Matlab: Dollar mazboot hai, Sone par pressure hai"

# ===== EMPLOYEE 1 - NEWS WALA =====
async def news(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Employee 1 Live khabar la raha hai...")
    price = get_gold_price()
    headlines = get_news()
    msg = "📢 EMPLOYEE 1 - LIVE REPORT\n\n"
    msg += f"💰 SONAY KA RATE: {price} Dollar (1 Ounce)\n\n📰 TAZA KHABRAIN:\n\n"
    for i, h in enumerate(headlines, 1):
        msg += f"{i}. {h}\n{samjhao(h)}\n\n"
    await update.message.reply_text(msg)

# ===== EMPLOYEE 2 - BIAS WALA =====
async def bias(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Employee 2 Bias nikal raha hai, ruko...")
    headlines = get_news()
    score = 0
    for h in headlines:
        hl = h.lower()
        if any(w in hl for w in ["dips", "falls", "slide", "slips", "low", "drop", "down", "pressure", "caps"]):
            score -= 1
        if any(w in hl for w in ["rises", "higher", "gains", "up", "surge", "record"]):
            score += 1
    if score < 0:
        msg = "📉 EMPLOYEE 2 - DAILY BIAS\n\nBIAS: DOWN / SELL ⬇️\n\nWajah: Zyada khabrain Sone ke khilaf hain. Dollar mazboot hai.\n\nBoss, aaj SELL ka mood hai, BUY se bacho."
    elif score > 0:
        msg = "📈 EMPLOYEE 2 - DAILY BIAS\n\nBIAS: UP / BUY ⬆️\n\nWajah: Zyada khabrain Sone ke haq mein hain.\n\nBoss, aaj BUY ka mood hai."
    else:
        msg = "➡️ EMPLOYEE 2 - DAILY BIAS\n\nBIAS: SIDEWAYS / RUK JAO\n\nWajah: Khabrain mili-juli hain, koi clear rasta nahi.\n\nBoss, aaj Trade mat karo, ruk jao."
    await update.message.reply_text(msg)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Boss! 2 Employee hazir hain:\n/news = Employee 1 - Khabar\n/bias = Employee 2 - Up ya Down")

if __name__ == "__main__":
    token = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
    app = ApplicationBuilder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("news", news))
    app.add_handler(CommandHandler("bias", bias))
    app.run_polling()
