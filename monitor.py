import asyncio
import urllib.parse
import logging

from playwright.async_api import async_playwright
from storage import Storage
from config import DEFAULT_POLL_INTERVAL, BOT_NAME

logger = logging.getLogger(__name__)


def _norm(text: str) -> str:
    return text.lower().strip()


async def check_booking_open(page, movie: str, city: str = None) -> bool:
    """
    Check if booking is open for a specific movie on BookMyShow.

    Navigates to the city/search page, finds the movie card that matches
    the searched title, and checks ONLY that card for booking vs notify-me state.
    """
    q = urllib.parse.quote(movie)
    if city:
        slug = _norm(city).replace(" ", "-")
        url = f"https://in.bookmyshow.com/explore/movies-{slug}?searchQuery={q}"
    else:
        url = f"https://in.bookmyshow.com/explore/home?searchQuery={q}"

    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(3000)

        movie_lower = _norm(movie)

        card_selectors = [
            "[class*='card']",
            "[class*='movie-card']",
            "[class*='movieCard']",
            "li[class*='movie']",
            "div[class*='__item']",
        ]

        matched_card = None
        for sel in card_selectors:
            cards = page.locator(sel)
            count = await cards.count()
            for i in range(count):
                card = cards.nth(i)
                try:
                    text = await card.inner_text()
                except Exception:
                    continue
                if movie_lower in _norm(text):
                    matched_card = card
                    break
            if matched_card:
                break

        if matched_card is None:
            logger.info(f"[BMS] No card found for '{movie}' on {url}")
            return False

        card_text = _norm(await matched_card.inner_text())

        for kw in ["notify me", "coming soon", "releasing soon", "register interest"]:
            if kw in card_text:
                logger.info(f"[BMS] '{movie}' card shows '{kw}' - not open")
                return False

        for kw in ["book tickets", "book now", "buy tickets", "buy now", "book"]:
            if kw in card_text:
                logger.info(f"[BMS] '{movie}' - BOOKING OPEN")
                return True

        logger.info(f"[BMS] '{movie}' card found, no booking keyword detected")
        return False

    except Exception as e:
        logger.warning(f"[BMS] Error checking '{movie}': {e}")
        return False


async def _llm_notification(movie: str, date: str, theater: str, city: str) -> str:
    """
    Ask the LLM to write a friendly, cinephile-tone booking notification.
    Falls back to a static message if LLM is unavailable.
    """
    try:
        from llm import _call_llm

        details = movie
        if date:
            details += f" on {date}"
        if theater:
            details += f" at {theater}"
        elif city:
            details += f" in {city}"

        messages = [
            {
                "role": "system",
                "content": (
                    f"You are {BOT_NAME}, an enthusiastic cinephile friend. "
                    "Write a SHORT (2-3 sentences max), excited message telling the user "
                    "that movie ticket booking just opened. Sound like a real friend texting, "
                    "not a bot. No markdown, just plain text."
                ),
            },
            {
                "role": "user",
                "content": f"Booking just opened for: {details}",
            },
        ]
        response = await _call_llm(messages)
        text = response.choices[0].message.content or ""
        if text.strip():
            return text.strip()
    except Exception as e:
        logger.warning(f"LLM notification failed, using fallback: {e}")

    # Static fallback
    loc = f" in {city}" if city else (f" at {theater}" if theater else "")
    date_str = f" on {date}" if date else ""
    q = urllib.parse.quote(movie)
    return (
        f"Booking is now open for {movie}{date_str}{loc}!\n"
        f"Book here: https://in.bookmyshow.com/explore/home?searchQuery={q}"
    )


async def monitor_loop(storage: Storage, app):
    """
    Background loop: check each active subscription on BMS and notify
    the user via Telegram when booking opens.
    """
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
                )
            )
            page = await context.new_page()

            try:
                while True:
                    try:
                        subs = await storage.list_subscriptions()
                        active = [s for s in subs if s.get("status") == "active"]

                        if not active:
                            await asyncio.sleep(DEFAULT_POLL_INTERVAL)
                            continue

                        for sub in active:
                            movie = sub.get("movie", "")
                            city = sub.get("city")

                            is_open = await check_booking_open(page, movie, city=city)

                            if is_open:
                                notification = await _llm_notification(
                                    movie=movie,
                                    date=sub.get("date"),
                                    theater=sub.get("theater"),
                                    city=city,
                                )
                                try:
                                    await app.bot.send_message(
                                        chat_id=sub["chat_id"],
                                        text=notification,
                                    )
                                    logger.info(
                                        f"Notified {sub['chat_id']} for '{movie}' (sub {sub['id']})"
                                    )
                                    await storage.mark_notified(sub["id"])
                                except Exception as e:
                                    logger.error(f"Failed to send notification: {e}")
                            else:
                                await storage.update_last_checked(sub["id"])

                            await asyncio.sleep(2)

                        await asyncio.sleep(DEFAULT_POLL_INTERVAL)

                    except asyncio.CancelledError:
                        raise
                    except Exception as e:
                        logger.error(f"Monitor loop error: {e}")
                        await asyncio.sleep(5)
            finally:
                await context.close()
                await browser.close()

    except asyncio.CancelledError:
        logger.info("Monitor loop cancelled")
    except Exception as e:
        logger.error(f"Monitor process error: {e}")
