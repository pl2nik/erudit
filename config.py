"""Конфигурация приложения из переменных окружения."""
import os
import secrets
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).parent.resolve()
load_dotenv(BASE_DIR / ".env")

BASE_URL = os.getenv("BASE_URL", "http://localhost:8000")

# IS_PRODUCTION включает безопасные cookies (Secure), строгие заголовки и т.д.
# Активируется либо переменной ERUDIT_ENV=production, либо если BASE_URL — https.
IS_PRODUCTION = (
    os.getenv("ERUDIT_ENV", "").lower() == "production"
    or BASE_URL.startswith("https://")
)

# В production SECRET_KEY обязателен: эфемерный случайный ключ обнулял бы все
# сессии при каждом рестарте (см. аудит H2). В dev допускаем авто-генерацию.
_secret = os.getenv("SECRET_KEY")
if not _secret:
    if IS_PRODUCTION:
        raise RuntimeError(
            "SECRET_KEY обязателен в production. Задайте переменную окружения "
            "SECRET_KEY (например: python -c \"import secrets;print(secrets.token_hex(32))\")."
        )
    _secret = secrets.token_hex(32)
SECRET_KEY = _secret

GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "")
DISCORD_CLIENT_ID = os.getenv("DISCORD_CLIENT_ID", "")
DISCORD_CLIENT_SECRET = os.getenv("DISCORD_CLIENT_SECRET", "")

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+asyncpg://erudit:erudit_dev_pw@localhost:5432/erudit",
)

# Флаги доступности OAuth
GOOGLE_OAUTH_ENABLED = bool(GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET)
DISCORD_OAUTH_ENABLED = bool(DISCORD_CLIENT_ID and DISCORD_CLIENT_SECRET)
