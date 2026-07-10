# Эрудит — многопользовательская онлайн-игра

Веб-версия классической настольной игры «Эрудит» (русский аналог Scrabble) на Python + FastAPI.
Без рекламы, без трекеров, без сборщика на фронтенде — один HTML, один JS, один CSS.

![status](https://img.shields.io/badge/status-active-success)
![python](https://img.shields.io/badge/python-3.10%2B-blue)
![license](https://img.shields.io/badge/license-MIT-green)

## Что внутри

### Игровая часть
- Поле 15×15 с бонусными клетками (×2/×3 буква и слово).
- Полное распределение фишек (102 + 3 звёздочки) и стоимостей букв для русского и английского.
- Подсчёт очков со всеми множителями + бонус «Эрудит» (+15 за все 7 фишек).
- **Замена выставленной звёздочки** буквой с руки (правило русского Скрэбла) — бесплатное действие.
- Чат в комнате, история ходов, попытка предпросмотра очков до отправки.
- Таймер на ход, переподключение при разрыве WebSocket.
- Словарь ~1.45 млн слов с морфофильтром pymorphy3 (только существительные в им.п.).
- Боты трёх уровней сложности с улучшенной эндшпиль-эвристикой (закрытие мешка, бинго-бонус).

### Платформа
- Аккаунты: локальные (логин/пароль через bcrypt) + OAuth Google и Discord.
- Профили, статистика, история игр, рейтинг ELO, таблица лидеров.
- Лобби, быстрая игра (`/api/rooms/quickplay`), приватные комнаты с паролем.
- Слово дня, онлайн-статистика на главной (`/api/stats`).

### Интерфейс
- SPA на vanilla JS с hash-роутингом — никакого React/Vite.
- Адаптивная сетка: панели и доска растягиваются под окно (`dvh`, `clamp`, `min()`).
- 4 темы + переключаемый размер шрифта / плотность / гарнитура / контраст.
- Радио-плеер в навбаре (5 встроенных станций + произвольный URL).
- Конфетти при победе, опционально звуковые эффекты, подтверждение хода.

### Безопасность
- bcrypt для паролей, JWT-куки `httponly + samesite=lax`, флаг `Secure`
  включается автоматически в production.
- CSP, X-Frame-Options=DENY, X-Content-Type-Options=nosniff, Referrer-Policy, HSTS.
- IP-throttle на `/auth/login` и `/auth/register` (8 попыток / 5 мин).
- Rate limiting REST: 100 RPM на пару `(cookie, path)`.
- Подробнее см. [`docs/SECURITY.md`](docs/SECURITY.md).

## Быстрый старт

```bash
# 1. Установка зависимостей
pip install -r requirements.txt

# 2. (один раз) Скачать словарь
python scripts/download_dict.py

# 3. Конфиг
cp .env.example .env
# отредактируйте SECRET_KEY и (опционально) OAuth-ключи

# 4. Запуск
python server.py
```

Откройте <http://localhost:8000> в нескольких вкладках или устройствах.

При первом запуске pymorphy3 один раз прогонит словарь через морфоанализатор
(минута-две) и закэширует результат в `data/words.txt.nouns_nom_sg.cache` —
дальше старт мгновенный.

## Конфигурация (`.env`)

| Переменная | По умолчанию | Описание |
|------------|--------------|----------|
| `SECRET_KEY` | случайный | Подпись JWT и сессий. **Обязательно** задать в production. |
| `BASE_URL` | `http://localhost:8000` | Внешний URL (для OAuth-callback). |
| `ERUDIT_ENV` | `` | `production` → включает `Secure` cookie и HSTS. |
| `DATABASE_URL` | `sqlite+aiosqlite:///data/erudit.db` | SQLAlchemy URL. |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | — | Google OAuth (опционально). |
| `DISCORD_CLIENT_ID` / `DISCORD_CLIENT_SECRET` | — | Discord OAuth (опционально). |
| `LOG_LEVEL` | `INFO` | Уровень логов (`DEBUG`/`INFO`/`WARNING`). |
| `HOST` / `PORT` | `0.0.0.0` / `8000` | Адрес и порт сервера. |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` | IP reverse-proxy, чьим `X-Forwarded-*` доверять. |
| `POSTGRES_PASSWORD` | — | Пароль БД для docker-compose. |

## Структура проекта

```
erudit/
├─ server.py            FastAPI + WebSocket + security middleware
├─ auth.py              Локальный логин и OAuth (Google, Discord)
├─ config.py            Конфиг из .env
├─ db.py                SQLAlchemy-модели
├─ game/                Чистая игровая логика
│  ├─ board.py          Поле 15×15
│  ├─ letters.py        Распределение/стоимость букв (ru/en)
│  ├─ rules.py          Валидация хода и подсчёт очков
│  ├─ dictionary.py     Trie + морфофильтр pymorphy3 + кэш
│  ├─ state.py          RoomManager, Player, Room
│  ├─ bots.py           ИИ (3 уровня сложности)
│  └─ definitions.py    Викисловарь
├─ static/              Фронтенд: index.html / app.js / style.css
├─ scripts/             Утилиты (загрузка словаря)
├─ tests/               pytest
├─ docs/                Документация (архитектура, безопасность)
├─ data/                БД и словари (gitignored; словарь качает scripts/download_dict.py)
├─ requirements.txt
└─ pyproject.toml
```

См. также [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## API (обзор)

### REST

| Метод | Путь | Назначение |
|-------|------|------------|
| `GET` | `/api/rooms` | Список открытых комнат + размер словаря |
| `POST` | `/api/rooms` | Создание комнаты |
| `POST` | `/api/rooms/quickplay` | Подбор/создание комнаты в один клик |
| `GET` | `/api/rooms/{id}` | Информация о комнате |
| `GET` | `/api/stats` | Онлайн, активные партии, слово дня |
| `GET` | `/api/define?word=…` | Определение из Викисловаря |
| `GET` | `/api/users/{username}` | Публичный профиль + история |
| `GET` | `/api/leaderboard` | Топ по ELO |
| `POST` | `/auth/register` / `/auth/login` / `/auth/logout` | Аккаунт |
| `GET` | `/auth/google/login` / `/auth/discord/login` | OAuth start |

### WebSocket

`ws://host:8000/ws/{room_id}` — двусторонний обмен JSON-сообщениями:

- `join`, `start`, `commit`, `check`, `exchange`, `pass`
- `blank_swap` — замена выставленной `*` буквой с руки
- `chat`, `kick`, `ready`, `add_bot`, `remove_bot`

## Деплой в production

```bash
cp .env.example .env   # SECRET_KEY, BASE_URL, POSTGRES_PASSWORD
docker compose up -d --build
```

Полный гайд (Caddy/nginx, systemd-вариант, бэкапы, мониторинг через `/healthz`) —
в [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

## Тесты

```bash
pytest -q
```

CI (GitHub Actions) гоняет тесты и проверяет сборку Docker-образа на каждый push/PR.

## Лицензия

MIT — делайте что хотите, но если нашли уязвимость или баг, напишите автору.

**Автор:** iliy05032004@gmail.com
