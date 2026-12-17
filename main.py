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

def samjhao(headline):
    h = headline.lower()
    if any(w in h for w in ["dips", "falls", "slide", "slips", "low", "drop", "down"]):
        return "👉 Matlab: Sona NEECHAY gaya, Khabar BURI hai Sone ke liye"
    if any(w in h for w in ["rises", "higher", "gains", "up", "surge", "record"]):
        return "👉 Matlab: Sona UPAR gaya, Khabar ACHI hai Sone ke liye"
    return "👉 Matlab: Dollar mazboot hai, Sone par pressure hai"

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

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Boss! /news likho, Employee 1 Urdu mein samjha kar batayega.")

async def news(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Employee 1 Live khabar la raha hai, 5 second ruko...")
    price = get_gold_price()
    headlines = get_news()
    msg = "📢 EMPLOYEE 1 - LIVE REPORT (Urdu Mein)\n\n"
    msg += f"💰 SONAY KA LIVE RATE: {price} Dollar (1 Ounce)\n\n"
    msg += "📰 TAZA KHABRAIN:\n\n"
    for i, h in enumerate(headlines, 1):
        msg += f"{i}. {h}\n{samjhao(h)}\n\n"
    msg += "---\nMANAGER KA MASHWARA:\nAaj khabrain mili-juli hain. Boss, thora ruk kar Employee 2 ka bias dekhtay hain."
    await update.message.reply_text(msg)

if __name__ == "__main__":
    token = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
    app = ApplicationBuilder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("news", news))
    app.run_polling()
