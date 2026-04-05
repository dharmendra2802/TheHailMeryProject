import logging

from telegram import Update, ReplyKeyboardRemove
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)
from telegram.constants import ChatAction

from config import TELEGRAM_TOKEN
from llm import run_agent_turn, reset_user_state, set_user_location
from config import BOT_NAME
import httpx

logger = logging.getLogger(__name__)


async def _reverse_geocode(lat: float, lon: float):
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(
                "https://nominatim.openstreetmap.org/reverse",
                params={"lat": lat, "lon": lon, "format": "json"},
                headers={"User-Agent": "MovieTicketWatcherBot/1.0"},
            )
            r.raise_for_status()
            addr = r.json().get("address", {})
            return (
                addr.get("city")
                or addr.get("town")
                or addr.get("village")
                or addr.get("state_district")
                or addr.get("state")
            )
    except Exception as e:
        logger.warning(f"Reverse geocode failed: {e}")
        return None


async def handle_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    reset_user_state(update.effective_chat.id)
    await update.message.reply_text(
        f"Hey! I'm {BOT_NAME} - your cinephile buddy.\n\n"
        "I can chat about movies, tell you if tickets are on sale, and alert you "
        "the moment booking opens on BookMyShow.\n\n"
        "Just talk to me naturally. Try:\n"
        "  - Check if Dune 3 tickets are out\n"
        "  - Track Mission Impossible 8 for me\n"
        "  - What theaters are there in Bangalore?\n\n"
        "You can also share your location and I will find shows near you.",
        reply_markup=ReplyKeyboardRemove(),
    )


async def handle_reset(update: Update, context: ContextTypes.DEFAULT_TYPE):
    reset_user_state(update.effective_chat.id)
    await update.message.reply_text("Fresh start! What movie are we talking about?")


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user_text = update.message.text.strip()
    if not user_text:
        return
    await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING)
    reply = await run_agent_turn(chat_id, user_text)
    await update.message.reply_text(reply)


async def handle_location(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    loc = update.message.location
    lat, lon = loc.latitude, loc.longitude
    await context.bot.send_chat_action(chat_id=chat_id, action=ChatAction.TYPING)
    city = await _reverse_geocode(lat, lon)
    set_user_location(chat_id, lat, lon, city)
    city_str = city or "unknown"
    agent_reply = await run_agent_turn(
        chat_id,
        (
            f"[System: User just shared their GPS location. Coordinates: {lat}, {lon}. "
            f"City resolved to: {city_str}. "
            "Acknowledge this naturally in your personality, tell them the city you detected, "
            "and ask what they want to do - search for movies or set a monitor for their area.]"
        ),
    )
    await update.message.reply_text(agent_reply)


def build_app():
    if not TELEGRAM_TOKEN:
        raise RuntimeError("TELEGRAM_TOKEN environment variable not set")
    app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", handle_start))
    app.add_handler(CommandHandler("reset", handle_reset))
    app.add_handler(MessageHandler(filters.LOCATION, handle_location))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    return app
