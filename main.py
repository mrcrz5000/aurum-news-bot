import os, json, urllib.request, xml.etree.ElementTree as ET
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes

def get_gold_price():
    try:
        url = "https://data-asg.goldprice.org/dbXRates/USD"
        with urllib.request.urlopen(url, timeout=10) as r:
            data = json.loads(r.read().decode())
            item = data['items'][0]
            return item['curr'], item['xauPrice'], item['chg']
    except Exception as e:
        return "USD", 0, 0

def get_gold_news():
    try:
        url = "https://news.google.com/rss/search?q=gold%20price%20dollar%20Federal%20Reserve&hl=en-US&gl=US&ceid=US:en"
        with urllib.request.urlopen(url, timeout=10) as r:
            root = ET.fromstring(r.read())
            titles = []
            for item in root.findall(".//item")[:5]:
                t = item.find("title").text
                titles.append(t)
            return titles
    except:
        return []

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Boss! Manager Online hai. /news likho - Employee 1 Live Report dega.")

async def news(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Employee 1 internet se Live khabar la raha hai, 5 second ruko...")
    curr, price, chg = get_gold_price()
    headlines = get_gold_news()
    msg = f"📢 EMPLOYEE 1 - LIVE NEWS REPORT\n\n"
    msg += f"💰 LIVE GOLD: {price} {curr}\nChange: {chg}\n\n"
    msg += "📰 TAZA KHABRAIN (Internet se):\n"
    if headlines:
        for i, h in enumerate(headlines, 1):
            msg += f"{i}. {h}\n\n"
    else:
        msg += "Khabar nahi mili, dobara try karo.\n\n"
    msg += "---\nMANAGER KA MASHWARA:\nAgar Gold upar hai aur khabrain Positive hain to Buy ka bias hai, warna Sell ka. Boss, aap Haan / Na batao."
    await update.message.reply_text(msg)

if __name__ == "__main__":
    token = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
    app = ApplicationBuilder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("news", news))
    app.run_polling()
