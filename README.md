# Movie Ticket Watcher Bot

This project runs a Telegram bot that watches movie booking pages (initially BookMyShow) and notifies you when booking opens.

Quick start

1. Create a Python virtual environment and install dependencies:

```bash
python -m venv .venv
source .venv/bin/activate  # or .venv\Scripts\activate on Windows
pip install -r requirements.txt
playwright install
```

2. Set your Telegram token as an environment variable:

```bash
export TELEGRAM_TOKEN=123456:ABC-DEF
# Windows (cmd): set TELEGRAM_TOKEN=123456:ABC-DEF
```

3. Run the bot:

```bash
python main.py
```

Commands

- `/subscribe <movie>` or `/subscribe movie=<name> format=IMAX date=YYYY-MM-DD theater=Name` — add a watch
- `/list` — list your subscriptions
- `/remove <id>` — remove a subscription

Notes

- Storage: subscriptions are saved to `subscriptions.json` (JSON file). This is simple and portable; switch to SQLite later if needed.
- The BookMyShow detection is a heuristic and may need site-specific selector tuning.

Environment (.env)

- You can store secrets locally in a `.env` file at the project root (recommended). Create `.env` by copying `.env.example` and filling `TELEGRAM_TOKEN`.

```bash
cp .env.example .env
# edit .env to add your token
```

- `.env` and `subscriptions.json` are ignored by git via `.gitignore`.

