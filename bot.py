import asyncio
import logging
import os
from datetime import datetime, time
from zoneinfo import ZoneInfo

import requests
from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import Application, CommandHandler, ContextTypes

logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
log = logging.getLogger("picks-bot")

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
ODDS_API_KEY = os.environ["ODDS_API_KEY"]
DAILY_CHAT_ID = os.environ.get("DAILY_CHAT_ID")
SPORT = os.environ.get("SPORT", "soccer_epl")
TZ = ZoneInfo("Europe/Madrid")
ODDS_URL = f"https://api.the-odds-api.com/v4/sports/{SPORT}/odds/"
MAX_EVENTS = 10
TELEGRAM_LIMIT = 3800


def fetch_events():
    params = {
        "apiKey": ODDS_API_KEY,
        "regions": "eu",
        "markets": "h2h",
        "oddsFormat": "decimal",
    }
    response = requests.get(ODDS_URL, params=params, timeout=15)
    response.raise_for_status()
    return response.json()


def start_time(event):
    raw = event.get("commence_time", "")
    if not raw:
        return "fecha desconocida"
    dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    return dt.astimezone(TZ).strftime("%d/%m %H:%M")


def summarize(event):
    prices = {}
    for bookmaker in event.get("bookmakers", []):
        for market in bookmaker.get("markets", []):
            if market.get("key") != "h2h":
                continue
            for outcome in market.get("outcomes", []):
                prices.setdefault(outcome["name"], []).append(outcome["price"])

    if not prices:
        return None

    rows = []
    for name, values in prices.items():
        avg_prob = sum(1 / p for p in values) / len(values)
        rows.append([name, avg_prob, max(values)])

    total = sum(row[1] for row in rows)
    for row in rows:
        row[1] = row[1] / total
    rows.sort(key=lambda row: row[1], reverse=True)

    home = event.get("home_team", "")
    away = event.get("away_team", "")
    lines = [f"<b>{home} vs {away}</b> ({start_time(event)})"]
    for name, prob, best in rows:
        lines.append(f"  {name}: {prob * 100:.1f}% probabilidad del mercado, mejor cuota {best:.2f}")
    favorite = rows[0][0]
    lines.append(f"  Favorito según el mercado: <b>{favorite}</b>")
    return "\n".join(lines)


def build_report(events):
    blocks = []
    for event in events[:MAX_EVENTS]:
        block = summarize(event)
        if block:
            blocks.append(block)
    if not blocks:
        return "No hay partidos con cuotas disponibles ahora mismo."
    return "\n\n".join(blocks)


async def send_long(chat_id, text, context):
    chunks = []
    current = ""
    for line in text.split("\n\n"):
        if len(current) + len(line) > TELEGRAM_LIMIT:
            chunks.append(current)
            current = line
        else:
            current = f"{current}\n\n{line}" if current else line
    if current:
        chunks.append(current)
    for chunk in chunks:
        await context.bot.send_message(
            chat_id=chat_id,
            text=chunk,
            parse_mode=ParseMode.HTML,
        )


async def hoy(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        events = await asyncio.to_thread(fetch_events)
    except requests.RequestException as exc:
        log.error("Error consultando cuotas: %s", exc)
        await update.message.reply_text("No pude obtener las cuotas ahora. Inténtalo más tarde.")
        return
    await send_long(update.effective_chat.id, build_report(events), context)


async def partido(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = " ".join(context.args).strip().lower()
    if not query:
        await update.message.reply_text("Uso: /partido nombre_de_un_equipo, por ejemplo /partido real madrid")
        return
    try:
        events = await asyncio.to_thread(fetch_events)
    except requests.RequestException as exc:
        log.error("Error consultando cuotas: %s", exc)
        await update.message.reply_text("No pude obtener las cuotas ahora. Inténtalo más tarde.")
        return
    matches = [
        e for e in events
        if query in e.get("home_team", "").lower() or query in e.get("away_team", "").lower()
    ]
    if not matches:
        await update.message.reply_text("No encontré ese partido en las próximas cuotas.")
        return
    await send_long(update.effective_chat.id, build_report(matches), context)


async def daily_job(context: ContextTypes.DEFAULT_TYPE):
    if not DAILY_CHAT_ID:
        return
    try:
        events = await asyncio.to_thread(fetch_events)
    except requests.RequestException as exc:
        log.error("Error en el envío diario: %s", exc)
        return
    await send_long(int(DAILY_CHAT_ID), "<b>Resumen de las 9:00</b>\n\n" + build_report(events), context)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Hola. Comandos:\n/hoy: resumen de partidos de hoy\n"
        "/partido nombre: buscar un equipo\n\n"
        "Las cuotas son información de mercado, no garantías de resultado."
    )


def main():
    app = Application.builder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("hoy", hoy))
    app.add_handler(CommandHandler("partido", partido))
    if DAILY_CHAT_ID:
        app.job_queue.run_daily(daily_job, time=time(9, 0, tzinfo=TZ))
    log.info("Bot en marcha")
    app.run_polling()


if __name__ == "__main__":
    main()

## Qué hace cada parte