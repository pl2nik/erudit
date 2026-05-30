"""Конфигурация приложения из переменных окружения."""
import os
import secrets
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).parent.resolve()
load_dotenv(BASE_DIR / ".env")

SECRET_KEY = os.getenv("SECRET_KEY") or secrets.token_hex(32)
BASE_URL = os.getenv("BASE_URL", "http://localhost:8000")

# IS_PRODUCTION включает безопасные cookies (Secure), строгие заголовки и т.д.
# Активируется либо переменной ERUDIT_ENV=production, либо если BASE_URL — https.
IS_PRODUCTION = (
    os.getenv("ERUDIT_ENV", "").lower() == "production"
    or BASE_URL.startswith("https://")
)

GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "")
DISCORD_CLIENT_ID = os.getenv("DISCORD_CLIENT_ID", "")
DISCORD_CLIENT_SECRET = os.getenv("DISCORD_CLIENT_SECRET", "")

DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite+aiosqlite:///{BASE_DIR}/data/erudit.db")

# Флаги доступности OAuth
GOOGLE_OAUTH_ENABLED = bool(GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET)
DISCORD_OAUTH_ENABLED = bool(DISCORD_CLIENT_ID and DISCORD_CLIENT_SECRET)
