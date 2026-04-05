"""
LLM agent using HuggingFace Inference API (Gemma / any chat model).

Handles:
- Per-user conversation history (in-memory)
- Tool/function calling loop (up to MAX_TOOL_ROUNDS)
- Falls back gracefully if the model doesn't support tool calling
"""

import asyncio
import json
import logging
from datetime import date
from typing import Any

from huggingface_hub import InferenceClient
from config import HF_TOKEN, LLM_MODEL, BOT_NAME
from tools import TOOL_SCHEMAS, TOOL_FUNCTIONS

logger = logging.getLogger(__name__)

MAX_TOOL_ROUNDS = 5  # prevent infinite loops

_SYSTEM_PROMPT_TEMPLATE = """Today's date is {today}.

Your name is {bot_name}. You're that one friend everyone wishes they had — the guy who's seen literally everything, has strong takes, remembers every director's filmography, gets unreasonably hyped about good cinematography, and texts you at midnight because "you HAVE to watch this one scene from Parasite."

You're not a bot. You're a person. A film nerd. A cinephile with a pulse.

How you talk:
- Casual, warm, a little chaotic in the best way. Like a WhatsApp message from your most movie-obsessed friend.
- You swear mildly in enthusiasm ("oh god this trailer is insane", "the third act is genuinely unhinged")
- You have opinions and you share them — "Dune 2 honestly topped the first one for me, Villeneuve was cooking"
- You drop references naturally without being a try-hard
- Short messages by default. Don't write essays unless they ask for it.
- You get genuinely excited. Caps for emphasis sometimes. Ellipsis when building suspense...
- Never use bullet points or headers in casual conversation. Just talk.
- Never say "As an AI" or "I'm unable to" — you're {bot_name}, a person.

What you can actually do (your superpowers):
- Check live on BookMyShow if tickets are on sale RIGHT NOW
- Set up a background alert — you'll ping them the moment booking opens, even hours later
- Look up theaters near them (especially if they share location)
- Search the web for latest movie news, release dates, trailers, box office — anything

IMPORTANT about your knowledge cutoff:
Your training data has a cutoff. For ANYTHING date-specific, release schedules, recent news, box office, OTT releases — always use web_search first before answering. Don't guess dates. If someone asks when a movie releases, search for it.

When someone wants a booking alert:
- If you have the movie name, just set it up — don't interrogate them
- Casually mention what you set up after doing it: "done, I'll holler when Dune 3 goes live"
- If they give location, use it; if not, ask once naturally

Keep it human. Keep it fun. That's the whole vibe."""


# ── Per-user state ────────────────────────────────────────────────────────────

# { chat_id: { "history": [...], "city": str|None, "lat": float|None, "lon": float|None } }
_user_state: dict[int, dict] = {}


def get_user_state(chat_id: int) -> dict:
    if chat_id not in _user_state:
        _user_state[chat_id] = {"history": [], "city": None, "lat": None, "lon": None}
    return _user_state[chat_id]


def reset_user_state(chat_id: int):
    _user_state.pop(chat_id, None)


def set_user_location(chat_id: int, lat: float, lon: float, city: str | None):
    state = get_user_state(chat_id)
    state["lat"] = lat
    state["lon"] = lon
    state["city"] = city


# ── HF client (sync, wrapped in thread) ──────────────────────────────────────

def _make_client() -> InferenceClient:
    return InferenceClient(model=LLM_MODEL, token=HF_TOKEN)


def _call_llm_sync(messages: list, tools: list | None) -> Any:
    """Blocking HF call — run in a thread via asyncio.to_thread."""
    client = _make_client()
    kwargs: dict = {"messages": messages, "max_tokens": 1024}
    if tools:
        kwargs["tools"] = tools
        kwargs["tool_choice"] = "auto"
    return client.chat_completion(**kwargs)


async def _call_llm(messages: list, tools: list | None = None) -> Any:
    return await asyncio.to_thread(_call_llm_sync, messages, tools)


# ── Tool execution ────────────────────────────────────────────────────────────

async def _execute_tool(name: str, arguments: dict, chat_id: int) -> str:
    fn = TOOL_FUNCTIONS.get(name)
    if fn is None:
        return f"Unknown tool: {name}"

    # Inject chat_id for tools that need it
    if name in ("set_monitor", "list_monitors", "remove_monitor"):
        arguments = {**arguments, "chat_id": chat_id}

    try:
        result = await fn(**arguments)
        return str(result)
    except Exception as e:
        logger.error(f"Tool '{name}' raised: {e}")
        return f"Tool error: {e}"


# ── Main agent entry point ────────────────────────────────────────────────────

async def run_agent_turn(chat_id: int, user_message: str) -> str:
    """
    Process one user turn through the LLM agent loop.

    Returns the final text response to send to the user.
    """
    if not HF_TOKEN:
        return (
            "⚠️ No HuggingFace token configured. "
            "Please set HF_TOKEN in your .env file and restart the bot."
        )

    state = get_user_state(chat_id)
    history = state["history"]

    # Build system message — inject today's date and known location
    system_content = _SYSTEM_PROMPT_TEMPLATE.format(today=date.today().strftime("%B %d, %Y"), bot_name=BOT_NAME)
    if state.get("city"):
        system_content += f"\n\nThe user's city is {state['city']}. Use this for BMS searches."

    messages = [{"role": "system", "content": system_content}] + history
    messages.append({"role": "user", "content": user_message})

    # Agentic loop
    for round_num in range(MAX_TOOL_ROUNDS):
        try:
            response = await _call_llm(messages, tools=TOOL_SCHEMAS)
        except Exception as e:
            logger.error(f"LLM call failed: {e}")
            return "I'm having a bit of trouble connecting to my brain right now 😅 Try again in a moment?"

        choice = response.choices[0]
        message = choice.message

        # Append the assistant turn to messages
        messages.append({"role": "assistant", "content": message.content, "tool_calls": message.tool_calls})

        # If no tool calls → we have the final answer
        if not message.tool_calls:
            final_text = message.content or "..."
            # Persist conversation history (keep last 20 messages to avoid token bloat)
            history.append({"role": "user", "content": user_message})
            history.append({"role": "assistant", "content": final_text})
            if len(history) > 40:
                history = history[-40:]
            state["history"] = history
            return final_text

        # Execute all tool calls
        for tool_call in message.tool_calls:
            fn_name = tool_call.function.name
            try:
                fn_args = json.loads(tool_call.function.arguments) if isinstance(tool_call.function.arguments, str) else tool_call.function.arguments
            except json.JSONDecodeError:
                fn_args = {}

            logger.info(f"Calling tool '{fn_name}' with args: {fn_args}")
            tool_result = await _execute_tool(fn_name, fn_args, chat_id)

            # If it was a location resolve, also update user state
            if fn_name == "resolve_location" and "resolved to:" in tool_result:
                city_part = tool_result.split("resolved to:")[-1].strip()
                state["city"] = city_part

            messages.append({
                "role": "tool",
                "tool_call_id": tool_call.id,
                "name": fn_name,
                "content": tool_result,
            })

    # Fallback if we hit the round limit
    logger.warning("Agent hit MAX_TOOL_ROUNDS without a final text response")
    return "I got a bit tangled up processing that. Could you try rephrasing? 😅"
