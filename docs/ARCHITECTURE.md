# Архитектура Эрудита

Краткое описание устройства проекта для разработчиков.

## Обзор

Это однопроцессное Python-приложение поверх **FastAPI** + **Starlette WebSocket** + **asyncio**.
Состояние комнат хранится в памяти процесса (`RoomManager`), пользователи и
история игр — в SQLite через `SQLAlchemy async`.

Фронтенд — vanilla JS SPA с hash-роутингом (`#/route`), без сборщика и
без зависимостей. Стили — один `static/style.css` на CSS-переменных
с переключаемыми темами (`html[data-theme="…"]`).

## Дерево

```
erudit/
├── server.py           Точка входа: HTTP-роуты, WebSocket-хаб, middleware
├── auth.py             Локальный логин + OAuth (Google, Discord), JWT-куки
├── config.py           Переменные окружения, IS_PRODUCTION
├── db.py               SQLAlchemy-модели (User, Game, GamePlayer, Room)
├── game/               Чистая игровая логика (без I/O)
│   ├── board.py        15×15, бонусные клетки
│   ├── letters.py      Распределение и стоимость букв (ru/en)
│   ├── rules.py        Валидация хода, подсчёт очков, поиск слов
│   ├── dictionary.py   Trie + морфофильтр pymorphy3, кэш на диске
│   ├── state.py        RoomManager, Player, Room — главный конечный автомат
│   ├── bots.py         Стратегия ИИ (3 уровня сложности)
│   └── definitions.py  Викисловарь HTTP-клиент
├── static/             Фронтенд (SPA)
├── tests/              pytest (rules, dictionary)
├── data/               БД и словари (gitignored, кроме *.txt)
├── scripts/            Утилиты (загрузка словаря)
└── docs/               Эта документация
```

## Ключевые потоки данных

### Ход игрока

1. Клиент шлёт по WebSocket `{type:"commit", placements:[…]}`.
2. `server.py::ws_endpoint` → `room.commit_move(...)` под `locks[room_id]`.
3. `rules.validate_and_score()` собирает все слова (главное + перпендикуляры),
   проверяет каждое в `Dictionary.is_valid()` (Trie за O(len)).
4. Очки прибавляются игроку, история пополняется, фишки добираются
   из мешка, ход переходит → broadcast полного состояния.

### Замена `*` буквой с руки (Russian Scrabble rule)

См. `state.py::blank_swap` — бесплатное действие, не тратит ход.
Звёздочка с поля возвращается в мешок (в реализации — на стойку),
буква с руки занимает её клетку.

### WebSocket-аутентификация

Cookie `erudit_session` (JWT, bcrypt-password) → `get_or_create_user_for_ws`
вытаскивает или создаёт гостевого `User`. Anonymous может играть,
но статистика не записывается в БД.

## Безопасность

- Bcrypt для паролей (truncate на 72 байтах).
- IP-throttle на `/auth/login` и `/auth/register` (8 попыток / 5 мин).
- Security headers middleware: CSP, X-Frame-Options=DENY, X-Content-Type-Options=nosniff,
  Referrer-Policy, Permissions-Policy. HSTS — только в production.
- Куки `httponly + samesite=lax`, флаг `secure` автоматически при HTTPS BASE_URL
  или `ERUDIT_ENV=production`.
- Rate limiter в памяти (`server.py::check_rate_limit`) — 100 запросов/мин/cookie/path.
- OAuth state хранится на сервере с TTL 10 мин (защита от CSRF и cross-cookie issues).
- Все размеры и числовые поля валидируются в `auth.py` и `server.py`.

## Производительность

- Словарь грузится один раз при старте, Trie + `set`. Морфофильтр кэшируется
  на диск (`data/words.txt.nouns_nom_sg.cache`), на повторных запусках
  pymorphy3 даже не импортируется.
- Состояние комнат — только в RAM. Старые комнаты выметаются `cleanup_old`.
- Боты: эвристика на основе случайной выборки слов + бонусов.
  Hard добавляет endgame-логику и бинго-бонус +20 за все 7 фишек.
