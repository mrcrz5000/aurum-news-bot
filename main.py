import os
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Assalam-o-Alaikum Boss! Main Manager hoon. Mere neechay 4 Employees hain.\n\n/news likho - Employee 1 ki report aayegi")

async def news(update: Update, context: ContextTypes.DEFAULT_TYPE):
    report = """📢 EMPLOYEE 1 - NEWS REPORT (Gold / Dollar)

1. Duniya Mein Kya Ho Raha Hai:
- America mein jobs data strong aaya hai
- Dollar mazboot ho raha hai

2. Gold Par Asar:
- Khabar NEGATIVE hai Gold ke liye
- Agar Dollar strong rehta hai to Gold neechay aa sakta hai

3. Chances:
- Positive Khabar: 30%
- Negative Khabar: 70%

4. Employee 1 Ka Mashwara:
- Aaj Gold par pressure hai, Buy mein jaldi mat karo.

---
MANAGER KA MASHWARA:
Employee 1 ki report ke hisaab se aaj Sell ka bias zyada hai. Kya hum is par amal karein? Boss, Haan / Na batao."""
    await update.message.reply_text(report)

async def bias(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("EMPLOYEE 2 - DAILY BIAS: Aaj ka bias DOWN hai. (Abhi test mode)")

async def entry(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("EMPLOYEE 3 - ENTRY ZONE: 1H / 4H dekh kar zone bataega. (Abhi test mode)")

async def perfect(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("EMPLOYEE 4 - PERFECT ENTRY: Order Block / FVG dekh kar Exact Entry, SL, TP bataega. (Abhi test mode)")

if __name__ == "__main__":
    token = os.getenv("BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
    app = ApplicationBuilder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("news", news))
    app.add_handler(CommandHandler("bias", bias))
    app.add_handler(CommandHandler("entry", entry))
    app.add_handler(CommandHandler("perfect", perfect))
    app.run_polling()
