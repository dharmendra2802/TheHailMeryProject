import os
from pathlib import Path
from dotenv import load_dotenv

# Load .env file if it exists (takes priority over system env)
env_path = Path(__file__).parent / ".env"
load_dotenv(env_path if env_path.exists() else None)

# ── Telegram ─────────────────────────────────────────────────────────────────
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")

# ── HuggingFace / LLM ────────────────────────────────────────────────────────
HF_TOKEN = os.environ.get("HF_TOKEN")
LLM_MODEL = os.environ.get("LLM_MODEL", "google/gemma-3-27b-it")
BOT_NAME = os.environ.get("BOT_NAME", "Arlo")

# ── Monitor ───────────────────────────────────────────────────────────────────
DEFAULT_POLL_INTERVAL = int(os.environ.get("POLL_INTERVAL_SECONDS", "60"))

# ── Storage ───────────────────────────────────────────────────────────────────
SUBSCRIPTIONS_FILE = os.environ.get("SUBSCRIPTIONS_FILE", "subscriptions.json")

# ── Site ──────────────────────────────────────────────────────────────────────
DEFAULT_SITE = os.environ.get("DEFAULT_SITE", "bookmyshow")
