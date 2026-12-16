import os
import logging
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes

# Token Render se aayega, yahan nahi likhna
TOKEN = os.getenv("BOT_TOKEN")

logging.basicConfig(level=logging.INFO)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Assalam-o-Alaikum! Main AURUM NEWS hoon.\n\n"
        "Boss ke liye commands:\n"
        "/news - Aaj ki khabar\n"
        "/order - Employee ko kaam dena\n"
        "/report - Manager se report lena\n\n"
        "Ab main poori company ban gaya hoon!"
    )

async def news(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "AURUM NEWS: Aaj ki bari khabar - Aapki company ab online ho gayi hai!"
    )

async def order(update: Update, context: ContextTypes.DEFAULT_TYPE):
    task = " ".join(context.args) if context.args else "koi kaam nahi diya"
    await update.message.reply_text(
        f"Order mil gaya Boss!\nKaam: {task}\nEmployee kaam par lag gaya hai."
    )

async def report(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Manager Report:\n- Employee: Kaam par hai\n- News: Tayyar hai\n- Company: Chal rahi hai"
    )

if __name__ == "__main__":
    app = ApplicationBuilder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("news", news))
    app.add_handler(CommandHandler("order", order))
    app.add_handler(CommandHandler("report", report))
    print("AURUM NEWS Bot chal raha hai...")
    app.run_polling()
