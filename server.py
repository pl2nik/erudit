"""Веб-сервер Эрудита: FastAPI + WebSocket + Auth + БД + Rate Limiting."""
import asyncio
import json
import random
import time
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Dict, Optional, Tuple

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Depends, Query, Cookie, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.middleware.sessions import SessionMiddleware

from config import SECRET_KEY, GOOGLE_OAUTH_ENABLED, DISCORD_OAUTH_ENABLED, IS_PRODUCTION
from db import init_db, get_session, async_session_maker, User, Game, GamePlayer, Room
from auth import router as auth_router, get_current_user, get_or_create_user_for_ws, user_public, COOKIE_NAME
from game.dictionary import Dictionary
from game.rules import MoveError
from game.state import RoomManager
from game.definitions import fetch_definition
from game.bots import choose_bot_action


# Rate limiting
_rate_limiter = defaultdict(list)
_RATE_LIMIT_MAX = 100  # запросов в окно
_RATE_LIMIT_WINDOW = 60  # секунд


def rate_limit_key(path: str, cookies: Dict) -> str:
    # Ключ для rate limiting — IP (или cookie если нет IP)
    session_id = cookies.get(COOKIE_NAME, "")
    return f"{session_id}:{path}"


def check_rate_limit(path: str, cookies: Dict) -> Tuple[bool, str]:
    key = rate_limit_key(path, cookies)
    now = time.time()
    window_start = now - _RATE_LIMIT_WINDOW

    # Очистка старых запросов
    _rate_limiter[key] = [ts for ts in _rate_limiter[key] if ts > window_start]

    if len(_rate_limiter[key]) >= _RATE_LIMIT_MAX:
        return False, f"Слишком много запросов (max {_RATE_LIMIT_MAX} за {_RATE_LIMIT_WINDOW} сек)"

    _rate_limiter[key].append(now)
    return True, ""


BASE = Path(globals().get('__file__', 'server.py')).parent.resolve()
STATIC = BASE / "static"
DATA = BASE / "data"
DATA.mkdir(exist_ok=True)

dictionary = Dictionary(str(DATA / "words.txt"))
manager = RoomManager()

# room_id -> { player_id -> WebSocket }
connections: Dict[str, Dict[str, WebSocket]] = {}
locks: Dict[str, asyncio.Lock] = {}


app = FastAPI(title="Эрудит")
app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY, https_only=IS_PRODUCTION, same_site="lax")


# --- Security headers middleware ---
# CSP: разрешаем самосгенерированные ассеты + inline (есть legacy шаблоны),
# WebSocket к собственному origin, картинки и аудио — наружу (аватары OAuth,
# радио-стримы). HSTS — только в production (под HTTPS).
_CSP = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: https:; "
    "media-src 'self' https: http:; "
    "connect-src 'self' ws: wss:; "
    "font-src 'self' data:; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    # Базовые защиты от типовых атак
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
    response.headers.setdefault("Content-Security-Policy", _CSP)
    if IS_PRODUCTION:
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
    return response


app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")
app.include_router(auth_router)


@app.on_event("startup")
async def on_startup():
    await init_db()
    # manager уже инициализирован в модульном scope
    # Фоновая задача проверки таймеров
    asyncio.create_task(timer_loop())
    # Очистка старых комнат
    asyncio.create_task(cleanup_old())


# --- SPA-роуты ---

@app.get("/")
async def index():
    return FileResponse(str(STATIC / "index.html"))


# Короткая ссылка-приглашение: /join/<room_id>
# Редиректим на SPA-маршрут, где клиент уже сам попросит пароль при необходимости.
@app.get("/join/{room_id}")
async def join_invite(room_id: str):
    # Проверять существование здесь не обязательно — пусть клиент покажет понятную ошибку.
    return RedirectResponse(url=f"/#/join/{room_id}", status_code=302)


# Короткая ссылка на публичный профиль: /u/<username>
@app.get("/u/{username}")
async def user_short_link(username: str):
    return RedirectResponse(url=f"/#/profile/{username}", status_code=302)


# --- API: комнаты ---

@app.get("/api/rooms")
async def list_rooms(request: Request, cookies: Dict = Depends(lambda: {})):
    ok, err = check_rate_limit("/api/rooms", cookies)
    if not ok:
        raise HTTPException(429, detail=err)
    return {
        "rooms": manager.list_rooms(),
        "dictionary_size": len(dictionary),
        "oauth": {"google": GOOGLE_OAUTH_ENABLED, "discord": DISCORD_OAUTH_ENABLED},
    }


@app.post("/api/rooms")
async def create_room(payload: dict, user: Optional[User] = Depends(get_current_user)):
    name = (payload.get("name") or "Комната").strip()[:40] or "Комната"
    # ВАЖНО: нельзя использовать `or`, т.к. 0 — валидное значение для turn_seconds
    try: max_score = int(payload.get("max_score", 200))
    except (TypeError, ValueError): max_score = 200
    if max_score not in (150, 200, 250, 300, 400):
        max_score = 200
    try: max_players = int(payload.get("max_players", 4))
    except (TypeError, ValueError): max_players = 4
    max_players = max(2, min(4, max_players))
    try: min_players = int(payload.get("min_players", 2))
    except (TypeError, ValueError): min_players = 2
    min_players = max(2, min(max_players, min_players))
    try: turn_seconds = int(payload.get("turn_seconds", 120))
    except (TypeError, ValueError): turn_seconds = 120
    if turn_seconds not in (0, 60, 90, 120, 180, 300):
        turn_seconds = 120
    private = bool(payload.get("private"))
    # Пароль — только для приватных. Обрезаем и валидируем длину.
    password_raw = (payload.get("password") or "").strip() if private else ""
    if private and not password_raw:
        raise HTTPException(400, "Для приватной комнаты нужно указать пароль")
    if len(password_raw) > 64:
        raise HTTPException(400, "Пароль слишком длинный (макс. 64 символа)")
    password = password_raw or None

    room = manager.create_room(
        name=name,
        max_score=max_score,
        max_players=max_players,
        min_players=min_players,
        turn_seconds=turn_seconds,
        private=private,
        password=password,
        owner_id=user.id if user else None,
    )

    # Сохраняем комнату в БД
    async with async_session_maker() as sess:
        from datetime import datetime
        room_db = Room(
            id=room.id,
            name=room.name,
            max_score=room.max_score,
            max_players=room.max_players,
            min_players=room.min_players,
            turn_seconds=room.turn_seconds,
            private=room.private,
            owner_id=user.id if user else None,
            created_at=datetime.utcfromtimestamp(room.created_at) if room.created_at else datetime.utcnow(),
            started_at=datetime.utcfromtimestamp(room.created_at) if room.started else None,
        )
        sess.add(room_db)
        await sess.commit()
        await sess.refresh(room_db)

        # Если есть пароль — сохраняем
        if room.password:
            # При наличии пароля помечаем момент старта как время создания комнаты
            room_db.started_at = datetime.utcfromtimestamp(room.created_at) if room.created_at else datetime.utcnow()

    return {"room_id": room.id}


@app.get("/api/rooms/{room_id}")
async def get_room_info(room_id: str, request: Request):
    room = manager.get_room(room_id)
    if not room:
        raise HTTPException(404, "Комната не найдена")
    return {
        "id": room.id, "name": room.name,
        "max_score": room.max_score,
        "turn_seconds": room.turn_seconds,
        "players": len(room.players),
        "max_players": room.max_players,
        "started": room.started,
        "finished": room.finished,
        "private": room.private,
        "has_password": bool(room.password),
        "board": room.board.to_list(),
        "history": room.history,
        "chat": room.chat,
        "current_player_id": room.current_player_id,
        "players_list": [p.to_public() for p in room.players],
    }


@app.get("/api/stats")
async def site_stats():
    """Лёгкая статистика для главной: онлайн-игроки, активные комнаты,
    слово дня. Без авторизации, дешёвая в кэше браузера."""
    import datetime as _dt
    rooms = manager.list_rooms()
    # Считаем подключённых игроков через connections (по WebSocket-сокетам).
    online_players = 0
    active_games = 0
    for rid, conns in connections.items():
        room = manager.get_room(rid)
        if not room:
            continue
        if room.started and not room.finished:
            active_games += 1
        online_players += len(conns)
    # Слово дня: детерминированно по сегодняшней дате — каждые сутки новое,
    # но в течение дня все видят одно. Берём из множества допустимых слов.
    wod = None
    try:
        words_list = list(dictionary.words) if dictionary.words else []
        if words_list:
            seed = int(_dt.date.today().strftime("%Y%m%d"))
            # Берём слово длиной 5–8, чтобы было «солидно».
            import random as _r
            rng = _r.Random(seed)
            for _ in range(40):
                w = rng.choice(words_list)
                if 5 <= len(w) <= 8:
                    wod = w
                    break
            wod = wod or rng.choice(words_list)
    except Exception:
        wod = None
    return {
        "online_players": online_players,
        "open_rooms": len(rooms),
        "active_games": active_games,
        "dictionary_size": len(dictionary),
        "word_of_the_day": wod,
    }


@app.post("/api/rooms/quickplay")
async def quickplay(user: Optional[User] = Depends(get_current_user)):
    """Найти подходящую публичную комнату (не приватную, не начатую,
    есть свободное место) или создать новую с дефолтными настройками.
    Возвращает room_id."""
    for r in manager.rooms.values():
        if r.private or r.started or r.finished:
            continue
        if len(r.players) >= r.max_players:
            continue
        return {"room_id": r.id, "created": False}
    # Не нашли — создаём.
    room = manager.create_room(
        name="Быстрая игра",
        max_score=200,
        max_players=4,
        min_players=2,
        turn_seconds=120,
        private=False,
        password=None,
        owner_id=user.id if user else None,
    )
    return {"room_id": room.id, "created": True}


@app.get("/api/define")
async def define(word: str = Query(..., min_length=1, max_length=40)):
    ok, err = check_rate_limit("/api/define", {})
    if not ok:
        raise HTTPException(429, detail=err)
    text = await fetch_definition(word)
    return {"word": word, "definition": text}


# --- API: профили и статистика ---

@app.get("/api/users/{username}")
async def get_profile(username: str, session: AsyncSession = Depends(get_session)):
    ok, err = check_rate_limit("/api/users", {})
    if not ok:
        raise HTTPException(429, detail=err)
    result = await session.execute(select(User).where(User.username == username))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(404, "Пользователь не найден")
    # История последних игр
    games_q = await session.execute(
        select(Game, GamePlayer)
        .join(GamePlayer, GamePlayer.game_id == Game.id)
        .where(GamePlayer.user_id == user.id)
        .order_by(Game.started_at.desc())
        .limit(20)
    )
    history = []
    for g, gp in games_q.all():
        history.append({
            "game_id": g.id,
            "room_name": g.room_name,
            "started_at": g.started_at.isoformat() if g.started_at else None,
            "finished_at": g.finished_at.isoformat() if g.finished_at else None,
            "max_score": g.max_score,
            "final_score": gp.final_score,
            "is_winner": gp.is_winner,
            "words_played": gp.words_played,
            "best_word": gp.best_word,
            "best_word_score": gp.best_word_score,
        })
    return {"user": user_public(user), "bio": user.bio or "", "history": history}


@app.get("/api/leaderboard")
async def leaderboard(sort: str = "elo", limit: int = 50,
       session: AsyncSession = Depends(get_session)):
    col_map = {
        "elo": User.elo,
        "best_score": User.best_score,
        "games_won": User.games_won,
        "best_word_score": User.best_word_score,
        "total_words": User.total_words,
    }
    col = col_map.get(sort, User.elo)
    result = await session.execute(
        select(User).order_by(col.desc()).limit(min(100, max(1, limit)))
    )
    return {
        "sort": sort,
        "users": [user_public(u) for u in result.scalars().all()],
    }


@app.post("/api/profile")
async def update_profile(payload: dict, user: User = Depends(get_current_user),
       session: AsyncSession = Depends(get_session)):
    if not user:
        raise HTTPException(401, "Требуется авторизация")
    bio = (payload.get("bio") or "")[:500]
    user.bio = bio
    await session.merge(user)
    await session.commit()
    return {"ok": True}


@app.get("/api/player/{player_id}")
async def get_player_info(player_id: str, request: Request):
    """Получить информацию о игроке из комнаты."""
    # Ищем комнату, где есть этот игрок
    room = None
    for r in manager.rooms.values():
        if r.get_player(player_id):
            room = r
            break

    if not room:
        raise HTTPException(404, "Игрок не найден")

    player = room.get_player(player_id)
    if not player:
        raise HTTPException(404, "Игрок не найден")

    return {
        "player_id": player.id,
        "name": player.name,
        "user_id": player.user_id,
        "score": player.score,
        "rack_size": len(player.rack),
        "connected": player.connected,
        "words_played": player.words_played,
        "best_word": player.best_word,
        "best_word_score": player.best_word_score,
    }


@app.get("/api/rooms/{room_id}/players")
async def get_room_players(room_id: str, request: Request):
    """Получить список игроков в комнате."""
    room = manager.get_room(room_id)
    if not room:
        raise HTTPException(404, "Комната не найдена")

    return {
        "room_id": room.id,
        "players": [p.to_public() for p in room.players],
    }


@app.post("/api/rooms/{room_id}/players/{player_id}/exchange")
async def exchange_letters(room_id: str, player_id: str, payload: dict, request: Request):
    """Игрок меняет буквы на новые."""
    room = manager.get_room(room_id)
    if not room:
        raise HTTPException(404, "Комната не найдена")

    player = room.get_player(player_id)
    if not player:
        raise HTTPException(404, "Игрок не найден")

    # Проверка на очередь
    if room.current_player and room.current_player.id != player_id:
        raise HTTPException(403, "Сейчас не ваш ход")

    if room.finished:
        raise HTTPException(400, "Игра уже закончена")

    letters = (payload.get("letters") or [])
    if not letters:
        raise HTTPException(400, "Не указаны буквы для обмена")

    try:
        result = room.exchange(player_id, letters)
    except MoveError as e:
        raise HTTPException(400, str(e))

    return result


@app.post("/api/rooms/{room_id}/players/{player_id}/pass")
async def pass_turn(room_id: str, player_id: str, request: Request):
    """Игрок пропускает ход."""
    room = manager.get_room(room_id)
    if not room:
        raise HTTPException(404, "Комната не найдена")

    player = room.get_player(player_id)
    if not player:
        raise HTTPException(404, "Игрок не найден")

    # Проверка на очередь
    if room.current_player and room.current_player.id != player_id:
        raise HTTPException(403, "Сейчас не ваш ход")

    if room.finished:
        raise HTTPException(400, "Игра уже закончена")

    try:
        result = room.pass_turn(player_id)
    except MoveError as e:
        raise HTTPException(400, str(e))

    return result


# --- WebSocket ---

def _lock_for(room_id: str) -> asyncio.Lock:
    if room_id not in locks:
        locks[room_id] = asyncio.Lock()
    return locks[room_id]


async def broadcast(room_id: str):
    conns = connections.get(room_id, {})
    room = manager.get_room(room_id)
    if not room:
        return
    dead = []
    for pid, ws in list(conns.items()):
        try:
            state = room.private_state_for(pid)
            await ws.send_text(json.dumps({"type": "state", "state": state}, ensure_ascii=False))
        except Exception:
            dead.append(pid)
    for pid in dead:
        conns.pop(pid, None)


async def send_error(ws: WebSocket, message: str):
    try:
        await ws.send_text(json.dumps({"type": "error", "message": message}, ensure_ascii=False))
    except Exception:
        pass


async def persist_finished_game(room):
    """Сохранить завершённую игру в БД."""
    from datetime import datetime
    async with async_session_maker() as sess:
        g = Game(
            room_name=room.name,
            max_score=room.max_score,
            turn_seconds=room.turn_seconds,
            started_at=datetime.utcfromtimestamp(room.created_at),
            finished_at=datetime.utcnow(),
        )
        sess.add(g)
        await sess.flush()

        winner_user_id = None
        for p in room.players:
            gp = GamePlayer(
                game_id=g.id,
                user_id=p.user_id,
                guest_name=None if p.user_id else p.name,
                final_score=p.score,
                is_winner=(p.id == room.winner_id),
                words_played=p.words_played,
                best_word=p.best_word,
                best_word_score=p.best_word_score,
            )
            sess.add(gp)
            if p.id == room.winner_id and p.user_id:
                winner_user_id = p.user_id

            # Обновить статистику пользователя
            if p.user_id:
                u = await sess.get(User, p.user_id)
                if u:
                    u.games_played += 1
                    if p.id == room.winner_id:
                        u.games_won += 1
                    u.total_score += max(0, p.score)
                    u.best_score = max(u.best_score, p.score)
                    if p.best_word_score > u.best_word_score:
                        u.best_word_score = p.best_word_score
                        u.best_word = p.best_word
                    u.total_words += p.words_played

        g.winner_id = winner_user_id

        # ELO: простая система между всеми авторизованными
        rated = [p for p in room.players if p.user_id]
        if len(rated) >= 2:
            K = 24
            users_cache = {}
            for p in rated:
                users_cache[p.id] = await sess.get(User, p.user_id)

            for p in rated:
                u = users_cache[p.id]
                if not u:
                    continue
                delta = 0.0
                for q in rated:
                    if q.id == p.id:
                        continue
                    uq = users_cache[q.id]
                    if not uq:
                        continue
                    expected = 1 / (1 + 10 ** ((uq.elo - u.elo) / 400))
                    actual = 1.0 if p.score > q.score else (0.5 if p.score == q.score else 0.0)
                    delta += K * (actual - expected)
                u.elo += delta
        await sess.commit()


async def persist_active_rooms():
    """Периодически сохраняем активные комнаты в БД (persistence)."""
    from datetime import datetime
    async with async_session_maker() as sess:
        for rid, room in list(manager.rooms.items()):
            if room.started and not room.finished and not room.private:
                room_db = await sess.get(Room, rid)
                if not room_db:
                    room_db = Room(
                        id=rid,
                        name=room.name,
                        max_score=room.max_score,
                        max_players=room.max_players,
                        min_players=room.min_players,
                        turn_seconds=room.turn_seconds,
                        private=room.private,
                        owner_id=room.owner_id,
                        created_at=datetime.utcfromtimestamp(room.created_at),
                        started_at=datetime.utcfromtimestamp(room.created_at) if room.started else None,
                    )
                    sess.add(room_db)
                else:
                    room_db.name = room.name
                    room_db.max_score = room.max_score
                    room_db.owner_id = room.owner_id
                    room_db.created_at = datetime.utcfromtimestamp(room.created_at)
                    if room.started and not room_db.started_at:
                        room_db.started_at = datetime.utcfromtimestamp(room.created_at)
        await sess.commit()


async def cleanup_old():
    """Очистка старых комнат и сохранение завершённых игр."""
    from datetime import datetime
    async with async_session_maker() as sess:
        # Сохраняем завершённые игры перед удалением комнат
        for rid, room in list(manager.rooms.items()):
            if room.finished:
                await persist_finished_game(room)
                # Удаляем комнату из памяти
                manager.delete_room(rid)
        await sess.commit()


# ---------------------------------------------------------------------------
# Боты: один игровой драйвер на комнату — запускается, когда ход переходит к боту
# ---------------------------------------------------------------------------

bot_drivers: Dict[str, asyncio.Task] = {}


async def _run_bot_turn(room_id: str):
    """Драйвер ходов ботов. Пока текущий игрок — бот, делаем ход за ходом
    в одном и том же task'е (без рекурсии и без перепланирования self)."""
    try:
        while True:
            # «Думаем» 0.8–1.8 сек на каждый шаг, чтобы выглядело живо
            await asyncio.sleep(0.8 + random.random() * 1.0)
            room = manager.get_room(room_id)
            if not room or room.finished or not room.started:
                return
            cur = room.current_player
            if not cur or not cur.is_bot:
                return

            async with _lock_for(room_id):
                # Двойная проверка после захвата лока
                cur = room.current_player
                if not cur or not cur.is_bot:
                    return

                action, payload = choose_bot_action(
                    board=room.board,
                    rack=list(cur.rack),
                    dictionary=dictionary,
                    bag_size=len(room.bag),
                    used_words=room.used_words,
                    difficulty=cur.bot_difficulty,
                )
                try:
                    if action == "move":
                        room.make_move(cur.id, payload, dictionary)
                    elif action == "exchange":
                        room.exchange(cur.id, payload)
                    else:
                        room.pass_turn(cur.id)
                except MoveError:
                    # На всякий случай — если ИИ ошибся, бот просто пасует.
                    try:
                        room.pass_turn(cur.id)
                    except MoveError:
                        return

            if room.finished:
                await persist_finished_game(room)
                await broadcast(room_id)
                return

            await broadcast(room_id)
            # Цикл продолжится: если следующий игрок — снова бот, сыграем за него.
    finally:
        # Снимем self из реестра, чтобы новые ходы могли его перепланировать
        cur_task = bot_drivers.get(room_id)
        if cur_task is asyncio.current_task():
            bot_drivers.pop(room_id, None)


def maybe_schedule_bot_turn(room_id: str):
    """Если текущий игрок в комнате — бот, поставить его ход в очередь."""
    room = manager.get_room(room_id)
    if not room or room.finished or not room.started:
        return
    cur = room.current_player
    if not cur or not cur.is_bot:
        return
    # Если уже запланирован — не дублируем
    existing = bot_drivers.get(room_id)
    if existing and not existing.done():
        return
    bot_drivers[room_id] = asyncio.create_task(_run_bot_turn(room_id))


async def timer_loop():
    """Каждую секунду: проверяем истёкшие таймеры, авто-пас."""
    while True:
        await asyncio.sleep(1)
        # Периодически сохраняем активные комнаты (каждые 30 секунд)
        if random.randint(0, 30) == 0:
            await persist_active_rooms()
        to_broadcast = []
        for rid, room in list(manager.rooms.items()):
            if room.finished or not room.started:
                continue
            if room.turn_deadline is None:
                continue
            time_left = room.time_left()
            if time_left is None or time_left <= 0:
                async with _lock_for(rid):
                    try:
                        entry = room.timeout_current()
                    except MoveError:
                        entry = None
                if entry is not None:
                    to_broadcast.append(rid)
                    if room.finished:
                        await persist_finished_game(room)
        for rid in to_broadcast:
            await broadcast(rid)
            maybe_schedule_bot_turn(rid)


# Игровой цикл для ботов
@app.websocket("/ws/{room_id}")
async def ws_endpoint(ws: WebSocket, room_id: str):
    await ws.accept()
    room = manager.get_room(room_id)
    if not room:
        await send_error(ws, "Комната не найдена")
        await ws.close()
        return

    # Пытаемся достать юзера по куке
    session_cookie = ws.cookies.get(COOKIE_NAME)
    auth_user = await get_or_create_user_for_ws(session_cookie or "")

    player_id: str = ""
    player_name: str = ""

    try:
        raw = await ws.receive_text()
        msg = json.loads(raw)
        if msg.get("type") != "join":
            await send_error(ws, "Ожидалось сообщение join")
            await ws.close()
            return

        # Если авторизован — используем его ник и id
        if auth_user:
            player_name = auth_user.username
        else:
            player_name = (msg.get("name") or "Гость").strip()[:20] or "Гость"

        resumed_id = msg.get("player_id")

        async with _lock_for(room_id):
            existing = None
            if auth_user:
                for p in room.players:
                    if p.user_id == auth_user.id:
                        existing = p
                        break
            if not existing and resumed_id:
                existing = room.get_player(resumed_id)
            # Ботов нельзя "перехватить" по player_id
            if existing and existing.is_bot:
                existing = None

            if existing:
                player_id = existing.id
                existing.connected = True
                if auth_user:
                    existing.avatar_url = auth_user.avatar_url
            else:
                if room.started:
                    await send_error(ws, "Игра уже началась, новых игроков не добавить")
                    await ws.close()
                    return
                # Боты уже учтены в players
                if len(room.players) >= room.max_players:
                    await send_error(ws, "Комната заполнена")
                    await ws.close()
                    return
                # Пароль: требуется только для новых входящих в приватную комнату.
                # Владелец и ранее подключившиеся (resumed) заходят без пароля.
                if room.password:
                    is_owner = (auth_user is not None
                               and room.owner_id is not None
                               and auth_user.id == room.owner_id)
                    if not is_owner:
                        provided = (msg.get("password") or "").strip()
                        if provided != room.password:
                            await send_error(ws, "Неверный пароль комнаты")
                            await ws.send_text(json.dumps({"type": "need_password"}))
                            await ws.close()
                            return
                try:
                    player_id = uuid.uuid4().hex[:12]
                    room.add_player(player_id, player_name,
                       user_id=auth_user.id if auth_user else None,
                       avatar_url=auth_user.avatar_url if auth_user else None)
                except ValueError as e:
                    await send_error(ws, str(e))
                    await ws.close()
                    return

            connections.setdefault(room_id, {})[player_id] = ws

        await ws.send_text(json.dumps({
            "type": "joined",
            "player_id": player_id,
            "room_id": room_id,
            "authenticated": bool(auth_user),
        }, ensure_ascii=False))
        await broadcast(room_id)
        # На случай возобновления: если ход сейчас у бота — продолжим игру за него
        maybe_schedule_bot_turn(room_id)

        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            t = msg.get("type")
            game_finished_now = False

            async with _lock_for(room_id):
                if t == "start":
                    # Стартует только владелец комнаты
                    if room.owner_player_id and room.owner_player_id != player_id:
                        await send_error(ws, "Только владелец комнаты может начать игру")
                        continue
                    try:
                        # Должен быть хотя бы один человек в комнате
                        if not room.has_human_players():
                            await send_error(ws, "Нужен хотя бы один человек, чтобы начать игру")
                            continue
                        room.start()
                    except ValueError as e:
                        await send_error(ws, str(e))
                        continue
                elif t == "transfer_owner":
                    target = (msg.get("to") or "").strip()
                    if room.transfer_ownership(player_id, target):
                        pass
                    else:
                        await send_error(ws, "Не удалось передать корону")
                        continue
                elif t == "move":
                    placements = msg.get("placements") or []
                    try:
                        room.make_move(player_id, placements, dictionary)
                    except MoveError as e:
                        await send_error(ws, str(e))
                        continue
                    if room.finished:
                        game_finished_now = True
                elif t == "check":
                    # Предварительная проверка хода БЕЗ фиксации.
                    # Возвращает точное число очков (с учётом всех бонусов)
                    # и список слов. Стойку и доску не трогает.
                    placements = msg.get("placements") or []
                    result = room.check_move(player_id, placements, dictionary)
                    await ws.send_text(json.dumps({
                        "type": "check_result",
                        "ok": bool(result.get("ok")),
                        "score": result.get("score"),
                        "words": result.get("words") or [],
                        "error": result.get("error"),
                    }, ensure_ascii=False))
                    continue
                elif t == "exchange":
                    letters = msg.get("letters") or []
                    try:
                        room.exchange(player_id, letters)
                    except MoveError as e:
                        await send_error(ws, str(e))
                        continue
                elif t == "pass":
                    try:
                        room.pass_turn(player_id)
                    except MoveError as e:
                        await send_error(ws, str(e))
                        continue
                    if room.finished:
                        game_finished_now = True
                elif t == "blank_swap":
                    # Свободное действие: заменить «звёздочку» на доске
                    # своей реальной буквой того же значения. Ход НЕ
                    # переходит к следующему игроку.
                    try:
                        row = int(msg.get("row"))
                        col = int(msg.get("col"))
                    except (TypeError, ValueError):
                        await send_error(ws, "Некорректные координаты клетки")
                        continue
                    letter = (msg.get("letter") or "").strip()
                    try:
                        room.blank_swap(player_id, row, col, letter)
                    except MoveError as e:
                        await send_error(ws, str(e))
                        continue
                elif t == "chat":
                    text = (msg.get("text") or "").strip()
                    if text:
                        room.add_chat(player_id, text)
                elif t == "ping":
                    await ws.send_text(json.dumps({"type": "pong"}))
                    continue
                elif t == "add_bot":
                    if room.owner_player_id and room.owner_player_id != player_id:
                        await send_error(ws, "Только владелец комнаты может добавлять ботов")
                        continue
                    if room.started:
                        await send_error(ws, "Нельзя добавить бота: игра уже идёт")
                        continue
                    name = (msg.get("name") or "Бот").strip()[:20] or "Бот"
                    difficulty = (msg.get("difficulty") or "medium").strip()
                    try:
                        room.add_bot(name, difficulty=difficulty)
                    except ValueError as e:
                        await send_error(ws, str(e))
                        continue
                elif t == "remove_bot":
                    if room.owner_player_id and room.owner_player_id != player_id:
                        await send_error(ws, "Только владелец комнаты может удалять ботов")
                        continue
                    bot_pid = (msg.get("bot_id") or msg.get("player_id") or "").strip()
                    if not room.remove_bot(bot_pid):
                        await send_error(ws, "Бот не найден или игра уже идёт")
                        continue
                else:
                    await send_error(ws, f"Неизвестный тип: {t}")
                    continue

            if game_finished_now:
                await persist_finished_game(room)

            await broadcast(room_id)
            # Если ход перешёл к боту — поставить его шаг в очередь
            maybe_schedule_bot_turn(room_id)

    except WebSocketDisconnect:
        pass
    except Exception as e:
        try:
            await send_error(ws, f"Внутренняя ошибка: {e}")
        except Exception:
            pass
    finally:
        if room_id in connections and player_id in connections[room_id]:
            connections[room_id].pop(player_id, None)
        if player_id:
            room = manager.get_room(room_id)
            if room:
                p = room.get_player(player_id)
                if p:
                    p.connected = False
                # До старта — игрок полностью удаляется из комнаты
                if not room.started:
                    room.remove_player(player_id)
                # Удалим комнату если:
                # 1) в ней не осталось вообще игроков, ИЛИ
                # 2) до старта — нет ни одного подключённого человека, ИЛИ
                # 3) после старта — нет ни одного подключённого человека
                #    (бот сам с собой играть не должен — комната уходит в утиль).
                has_alive_human = room.has_connected_human()
                room_empty = not room.players
                if room_empty or not has_alive_human:
                    # Отменяем планируемого бота, если был
                    drv = bot_drivers.pop(room_id, None)
                    if drv and not drv.done():
                        drv.cancel()
                    manager.delete_room(room_id)
                    connections.pop(room_id, None)
                    locks.pop(room_id, None)
                else:
                    try:
                        await broadcast(room_id)
                    except Exception:
                        pass


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("server:app", host="0.0.0.0", port=8000, reload=False)
