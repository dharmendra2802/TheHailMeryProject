"""
Tool implementations for the LLM agent.

Each async function is callable by the LLM via tool/function calling.
They return plain-text strings so the LLM can summarise them naturally.
"""

import asyncio
import urllib.parse
import logging
import httpx
from ddgs import DDGS

from playwright.async_api import async_playwright
from storage import Storage
from config import DEFAULT_POLL_INTERVAL

logger = logging.getLogger(__name__)
_storage = Storage()


# ── Helpers ───────────────────────────────────────────────────────────────────

def _norm(text: str) -> str:
    return text.lower().strip()


async def _reverse_geocode(lat: float, lon: float) -> str | None:
    """Return city name from coordinates via Nominatim."""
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


async def _bms_check(movie: str, city: str | None) -> bool:
    """
    Scrape BookMyShow and return True only if the specific movie card
    shows a booking button (not Notify Me / Coming Soon).
    """
    q = urllib.parse.quote(movie)
    if city:
        slug = _norm(city).replace(" ", "-")
        url = f"https://in.bookmyshow.com/explore/movies-{slug}?searchQuery={q}"
    else:
        url = f"https://in.bookmyshow.com/explore/home?searchQuery={q}"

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
                return False

            card_text = _norm(await matched_card.inner_text())

            for kw in ["notify me", "coming soon", "releasing soon", "register interest"]:
                if kw in card_text:
                    return False

            for kw in ["book tickets", "book now", "buy tickets", "buy now", "book"]:
                if kw in card_text:
                    return True

            return False
        finally:
            await context.close()
            await browser.close()


# ── Tool functions (called by LLM) ────────────────────────────────────────────

async def check_booking_now(movie: str, city: str = None, theater: str = None, date: str = None) -> str:
    """
    Check right now whether tickets for a movie are on sale on BookMyShow.

    Returns a human-readable status string.
    """
    try:
        open_now = await _bms_check(movie, city)
        q = urllib.parse.quote(movie)
        link = f"https://in.bookmyshow.com/explore/home?searchQuery={q}"
        if open_now:
            loc = f" in {city}" if city else ""
            return f"✅ Booking is OPEN for '{movie}'{loc}! Book here: {link}"
        else:
            loc = f" in {city}" if city else ""
            return (
                f"⏳ Booking is NOT yet open for '{movie}'{loc}. "
                f"Still showing 'Notify Me' or not listed yet. Check back later: {link}"
            )
    except Exception as e:
        logger.error(f"check_booking_now error: {e}")
        return f"⚠️ Couldn't check BookMyShow right now ({e}). Try again in a bit."


async def set_monitor(
    chat_id: int,
    movie: str,
    city: str = None,
    theater: str = None,
    date: str = None,
    format: str = None,
    latitude: float = None,
    longitude: float = None,
) -> str:
    """
    Set up a background monitor that will alert the user when booking opens.

    Returns a confirmation string with the job ID.
    """
    try:
        sub = await _storage.add_subscription(
            chat_id=chat_id,
            movie=movie,
            city=city,
            theater=theater,
            date=date,
            format=format,
            latitude=latitude,
            longitude=longitude,
            interval_seconds=DEFAULT_POLL_INTERVAL,
        )
        parts = [f"movie='{movie}'"]
        if date:
            parts.append(f"date={date}")
        if city:
            parts.append(f"city={city}")
        elif theater:
            parts.append(f"theater={theater}")
        return (
            f"✅ Monitor set! I'll ping you the moment booking opens for {movie}. "
            f"Job ID: {sub['id']}  |  Checking every {DEFAULT_POLL_INTERVAL}s."
        )
    except Exception as e:
        logger.error(f"set_monitor error: {e}")
        return f"⚠️ Couldn't save the monitor ({e})."


async def list_monitors(chat_id: int) -> str:
    """Return a formatted list of active monitors for this user."""
    try:
        all_subs = await _storage.list_subscriptions()
        mine = [s for s in all_subs if s.get("chat_id") == chat_id]
        if not mine:
            return "You have no active monitors right now."
        lines = []
        for s in mine:
            loc = f", city={s['city']}" if s.get("city") else (f", theater={s['theater']}" if s.get("theater") else "")
            date = f", date={s['date']}" if s.get("date") else ""
            lines.append(f"• [{s['id']}] {s['movie']}{date}{loc} — {s['status']}")
        return "Your active monitors:\n" + "\n".join(lines)
    except Exception as e:
        return f"⚠️ Couldn't fetch monitors ({e})."


async def remove_monitor(chat_id: int, job_id: str) -> str:
    """Cancel a monitor by job ID."""
    try:
        # Safety: only allow removing the user's own subscriptions
        all_subs = await _storage.list_subscriptions()
        target = next((s for s in all_subs if s.get("id") == job_id and s.get("chat_id") == chat_id), None)
        if not target:
            return f"⚠️ No monitor with ID '{job_id}' found for your account."
        ok = await _storage.remove_subscription(job_id)
        if ok:
            return f"✅ Monitor for '{target['movie']}' (ID: {job_id}) has been cancelled."
        return "⚠️ Couldn't remove that monitor."
    except Exception as e:
        return f"⚠️ Error removing monitor ({e})."


async def get_theaters_near(city: str) -> str:
    """
    Scrape BookMyShow for cinema names in the given city.

    Returns a formatted list of theaters.
    """
    slug = _norm(city).replace(" ", "-")
    url = f"https://in.bookmyshow.com/explore/cinemas-{slug}"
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
                await page.goto(url, wait_until="domcontentloaded", timeout=30000)
                await page.wait_for_timeout(3000)

                # BMS cinema page lists venue names in various selectors
                name_selectors = [
                    "[class*='venue-name']",
                    "[class*='venueName']",
                    "[class*='cinema-name']",
                    "h3[class*='name']",
                    "p[class*='name']",
                ]
                names = []
                for sel in name_selectors:
                    els = page.locator(sel)
                    count = await els.count()
                    for i in range(count):
                        try:
                            t = (await els.nth(i).inner_text()).strip()
                            if t and t not in names:
                                names.append(t)
                        except Exception:
                            continue
                    if names:
                        break

                if not names:
                    return f"Couldn't find theaters in {city} on BookMyShow. Try checking {url} directly."

                return f"Theaters in {city} (BookMyShow):\n" + "\n".join(f"• {n}" for n in names[:20])
            finally:
                await context.close()
                await browser.close()
    except Exception as e:
        logger.error(f"get_theaters_near error: {e}")
        return f"⚠️ Couldn't fetch theaters for {city} ({e})."


async def resolve_location(latitude: float, longitude: float) -> str:
    """Convert a shared Telegram location (lat/lon) to a city name."""
    city = await _reverse_geocode(latitude, longitude)
    if city:
        return f"Location resolved to: {city}"
    return "Couldn't resolve your location to a city name. Please type your city manually."

async def web_search(query: str, max_results: int = 5) -> str:
    """
    Search the web via DuckDuckGo and return a short summary of results.
    Use this for any question about current events, release dates, cast, trailers,
    box office, or anything that might be newer than the LLM's training cutoff.
    """
    try:
        results = await asyncio.to_thread(_ddg_search, query, max_results)
        if not results:
            return f"No results found for: {query}"
        lines = [f"Web search results for: {query}\n"]
        for i, r in enumerate(results, 1):
            title = r.get("title", "")
            body = r.get("body", "")
            href = r.get("href", "")
            lines.append(f"{i}. {title}")
            if body:
                lines.append(f"   {body[:300]}")
            if href:
                lines.append(f"   Source: {href}")
            lines.append("")
        return "\n".join(lines)
    except Exception as e:
        logger.error(f"web_search error: {e}")
        return f"Search failed: {e}. Try rephrasing the query."


def _ddg_search(query: str, max_results: int) -> list:
    """Blocking DuckDuckGo search — called in a thread."""
    with DDGS() as ddgs:
        return list(ddgs.text(query, max_results=max_results))

# ── Tool schema for HF / OpenAI-style tool calling ───────────────────────────

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "check_booking_now",
            "description": (
                "Check RIGHT NOW whether movie ticket booking is open on BookMyShow India. "
                "Use this when the user asks if tickets are available for a movie."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "movie": {"type": "string", "description": "Full movie name, e.g. 'Dune 3'"},
                    "city": {"type": "string", "description": "City slug, e.g. 'mumbai', 'bangalore'. Optional."},
                    "theater": {"type": "string", "description": "Theater name filter. Optional."},
                    "date": {"type": "string", "description": "Date in YYYY-MM-DD. Optional."},
                },
                "required": ["movie"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_monitor",
            "description": (
                "Set up a background monitor that will notify the user automatically when "
                "booking opens for a specific movie. Use this when the user asks to be "
                "informed/notified/alerted when booking starts."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "movie": {"type": "string", "description": "Movie name to watch"},
                    "city": {"type": "string", "description": "City name. Optional."},
                    "theater": {"type": "string", "description": "Specific theater. Optional."},
                    "date": {"type": "string", "description": "Specific date YYYY-MM-DD. Optional."},
                    "format": {"type": "string", "description": "Format like IMAX, 4DX. Optional."},
                    "latitude": {"type": "number", "description": "User latitude if shared. Optional."},
                    "longitude": {"type": "number", "description": "User longitude if shared. Optional."},
                },
                "required": ["movie"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_monitors",
            "description": "List all active booking monitors/alerts for the current user.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remove_monitor",
            "description": "Cancel/remove a booking monitor by its job ID.",
            "parameters": {
                "type": "object",
                "properties": {
                    "job_id": {"type": "string", "description": "The monitor job ID to remove, e.g. 'sub_a1b2c3d4'"},
                },
                "required": ["job_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_theaters_near",
            "description": "Get a list of movie theaters in a city from BookMyShow.",
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {"type": "string", "description": "City name, e.g. 'bangalore', 'delhi'"},
                },
                "required": ["city"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "resolve_location",
            "description": "Convert GPS coordinates (from Telegram location share) to a city name.",
            "parameters": {
                "type": "object",
                "properties": {
                    "latitude": {"type": "number"},
                    "longitude": {"type": "number"},
                },
                "required": ["latitude", "longitude"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": (
                "Search the web for up-to-date information. Use this for release dates, "
                "trailers, cast, box office, OTT availability, news, or ANYTHING that "
                "might be newer than your training data. Always prefer this over guessing "
                "when asked about specific dates, recent events, or current status of a movie."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query, e.g. 'Dune 3 release date India 2026'"},
                    "max_results": {"type": "integer", "description": "Number of results, default 5"},
                },
                "required": ["query"],
            },
        },
    },
]

# Map tool name → async function (chat_id injected by agent where needed)
TOOL_FUNCTIONS = {
    "check_booking_now": check_booking_now,
    "set_monitor": set_monitor,
    "list_monitors": list_monitors,
    "remove_monitor": remove_monitor,
    "get_theaters_near": get_theaters_near,
    "resolve_location": resolve_location,
    "web_search": web_search,
}
