"""Веб-сервер Эрудита: FastAPI + WebSocket + Auth + БД + Rate Limiting."""
import asyncio
import ipaddress
import json
import logging
import os
import random
import socket
import time
import traceback
import uuid
from collections import defaultdict
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Dict, Optional, Tuple
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Depends, Query, Cookie, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.gzip import GZipMiddleware
from starlette.exceptions import HTTPException as StarletteHTTPException

from config import SECRET_KEY, GOOGLE_OAUTH_ENABLED, DISCORD_OAUTH_ENABLED, IS_PRODUCTION, BASE_URL
from db import init_db, get_session, async_session_maker, User, Game, GamePlayer, Room, utcnow as db_utcnow
from auth import router as auth_router, get_current_user, get_or_create_user_for_ws, user_public, COOKIE_NAME, hash_password, verify_password
from game.dictionary import Dictionary
from game.rules import MoveError
from game.state import RoomManager
from game.definitions import fetch_definition
from game.bots import choose_bot_action

# Логи в stdout — journald/docker собирают их сами. Уровень поднимается
# переменной LOG_LEVEL (DEBUG/INFO/WARNING), по умолчанию INFO.
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("erudit.server")


# Rate limiting
_rate_limiter = defaultdict(list)
_RATE_LIMIT_MAX = 100  # запросов в окно
_RATE_LIMIT_WINDOW = 60  # секунд

# Анти-флуд для WebSocket
_WS_MAX_MSGS = 40   # сообщений
_WS_WINDOW = 5      # за столько секунд


def client_ip(request: Optional[Request]) -> str:
    # Берём peer-IP сокета. X-Forwarded-* НЕ доверяем (их легко подделать без
    # доверенного прокси); за реверс-прокси настраивается ProxyHeadersMiddleware.
    if request is None or request.client is None:
        return "unknown"
    return request.client.host or "unknown"


def check_rate_limit(path: str, request: Optional[Request]) -> Tuple[bool, str]:
    # Ключ привязан к IP — смена cookie не обходит лимит (см. аудит H4), и
    # анонимы не делят один общий ключ.
    key = f"{client_ip(request)}:{path}"
    now = time.time()
    window_start = now - _RATE_LIMIT_WINDOW

    bucket = [ts for ts in _rate_limiter[key] if ts > window_start]

    if len(bucket) >= _RATE_LIMIT_MAX:
        _rate_limiter[key] = bucket
        return False, f"Слишком много запросов (max {_RATE_LIMIT_MAX} за {_RATE_LIMIT_WINDOW} сек)"

    bucket.append(now)
    _rate_limiter[key] = bucket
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


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: инициализация БД и фоновых задач.
    await init_db()
    tasks = [
        asyncio.create_task(timer_loop()),   # проверка таймеров ходов
        asyncio.create_task(cleanup_old()),  # очистка старых комнат
    ]
    try:
        yield
    finally:
        # Shutdown: аккуратно гасим фоновые задачи.
        for t in tasks:
            t.cancel()


app = FastAPI(title="Эрудит", lifespan=lifespan)
# Сжатие текстовых ассетов (JS/CSS/HTML/JSON) — крупнейший выигрыш по трафику.
# Аудиопоток радио помечается Content-Encoding: identity и не сжимается.
app.add_middleware(GZipMiddleware, minimum_size=1024)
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


# --- CSRF: проверка Origin для изменяющих запросов ---
# Дополнение к samesite=lax (см. SECURITY.md «известные ограничения»):
# браузер всегда шлёт Origin на cross-site POST — если он есть и не совпадает
# с нашим хостом, отклоняем. Запросы без Origin (curl, same-origin fetch в
# старых браузерах) пропускаем — от них cookie-CSRF не работает.
_ALLOWED_ORIGIN_HOSTS = {urlparse(BASE_URL).netloc.lower()} if BASE_URL else set()


@app.middleware("http")
async def csrf_origin_check(request: Request, call_next):
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        origin = request.headers.get("origin")
        if origin and origin.lower() != "null":
            origin_host = urlparse(origin).netloc.lower()
            allowed = _ALLOWED_ORIGIN_HOSTS | {request.headers.get("host", "").lower()}
            if origin_host not in allowed:
                log.warning("CSRF: отклонён %s %s с Origin=%s", request.method, request.url.path, origin)
                return JSONResponse({"detail": "Origin не допущен"}, status_code=403)
        elif origin:  # Origin: null — sandbox-iframe/redirect, не доверяем
            return JSONResponse({"detail": "Origin не допущен"}, status_code=403)
    return await call_next(request)


app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")
app.include_router(auth_router)


# --- Обработчики ошибок ---
# Для навигации браузером (Accept: text/html) на несуществующий путь отдаём
# оформленную страницу 404. Для API/AJAX — обычный JSON {detail}.
@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    wants_html = "text/html" in request.headers.get("accept", "")
    is_api = request.url.path.startswith(("/api", "/auth", "/static"))
    if exc.status_code == 404 and wants_html and not is_api:
        return FileResponse(str(STATIC / "404.html"), status_code=404)
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code,
                        headers=getattr(exc, "headers", None))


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
async def list_rooms(request: Request):
    ok, err = check_rate_limit("/api/rooms", request)
    if not ok:
        raise HTTPException(429, detail=err)
    return {
        "rooms": manager.list_rooms(),
        "dictionary_size": len(dictionary),
        "oauth": {"google": GOOGLE_OAUTH_ENABLED, "discord": DISCORD_OAUTH_ENABLED},
    }


@app.post("/api/rooms")
async def create_room(payload: dict, user: Optional[User] = Depends(get_current_user)):
    # Гостевой режим убран — создавать комнаты может только авторизованный.
    if user is None:
        raise HTTPException(401, "Войдите в аккаунт, чтобы создавать комнаты")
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
    # По умолчанию двухбуквенные слова разрешены.
    allow_two_letter = bool(payload.get("allow_two_letter_words", True))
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
        allow_two_letter_words=allow_two_letter,
    )

    # Сохраняем комнату в БД
    async with async_session_maker() as sess:
        from datetime import datetime, timezone
        room_db = Room(
            id=room.id,
            name=room.name,
            max_score=room.max_score,
            max_players=room.max_players,
            min_players=room.min_players,
            turn_seconds=room.turn_seconds,
            private=room.private,
            owner_id=user.id if user else None,
            created_at=datetime.fromtimestamp(room.created_at, tz=timezone.utc).replace(tzinfo=None) if room.created_at else db_utcnow(),
            started_at=datetime.fromtimestamp(room.created_at, tz=timezone.utc).replace(tzinfo=None) if room.started else None,
        )
        sess.add(room_db)
        await sess.commit()
        await sess.refresh(room_db)

        # Если есть пароль — сохраняем
        if room.password:
            # При наличии пароля помечаем момент старта как время создания комнаты
            room_db.started_at = datetime.fromtimestamp(room.created_at, tz=timezone.utc).replace(tzinfo=None) if room.created_at else db_utcnow()

    return {"room_id": room.id}


@app.get("/api/rooms/{room_id}")
async def get_room_info(room_id: str, request: Request):
    room = manager.get_room(room_id)
    if not room:
        raise HTTPException(404, "Комната не найдена")
    # Только метаданные: доска/история/чат уходят по WebSocket уже после
    # входа в комнату (с проверкой пароля) — иначе приватный чат утекал бы
    # любому, кто знает room_id.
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
    }


@app.get("/healthz")
async def healthz():
    """Liveness/readiness-проба для reverse-proxy, docker healthcheck и мониторинга.
    Проверяет соединение с БД; словарь проверяем по факту загрузки."""
    from sqlalchemy import text as _sql_text
    try:
        async with async_session_maker() as session:
            await session.execute(_sql_text("SELECT 1"))
    except Exception as e:
        log.warning("healthz: БД недоступна: %s", e)
        return JSONResponse({"status": "unhealthy", "db": "down"}, status_code=503)
    if not dictionary.words:
        return JSONResponse({"status": "unhealthy", "dictionary": "empty"}, status_code=503)
    return {"status": "ok"}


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
    if user is None:
        raise HTTPException(401, "Войдите в аккаунт, чтобы играть")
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
async def define(request: Request, word: str = Query(..., min_length=1, max_length=40)):
    ok, err = check_rate_limit("/api/define", request)
    if not ok:
        raise HTTPException(429, detail=err)
    text = await fetch_definition(word)
    return {"word": word, "definition": text}


# --- API: радио-прокси (для анализа частот через AnalyserNode) ---
# Браузерный AnalyserNode может читать аудиоданные только из same-origin или
# CORS-разрешённого источника. Радиопотоки CORS не отдают, поэтому проксируем
# их через свой сервер. Заодно — базовая защита от SSRF.

# Кураторский allowlist хостов (синхронизирован со списком в app.js).
_RADIO_ALLOWED_HOSTS = {
    "radiorecord.hostingradio.ru",
    "ep256.hostingradio.ru",
    "nashe1.hostingradio.ru",
    "chanson.hostingradio.ru",
    "pool.anison.fm",
    "streams.fluxfm.de",
}


async def _validate_stream_url(url: str) -> Tuple[bool, str]:
    """Разрешаем только http/https и публичные IP. Кураторские хосты — всегда ок;
    произвольные (свой поток) — после резолва и проверки на приватные адреса."""
    try:
        p = urlparse(url)
    except Exception:
        return False, "Некорректный URL"
    if p.scheme not in ("http", "https"):
        return False, "Допустимы только http/https"
    host = p.hostname
    if not host:
        return False, "Нет хоста в URL"
    if host in _RADIO_ALLOWED_HOSTS:
        return True, ""
    # Резолвим и убеждаемся, что это не внутренний адрес.
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, host, p.port or (443 if p.scheme == "https" else 80), 0, socket.SOCK_STREAM)
    except Exception:
        return False, "Не удалось разрешить хост"
    for info in infos:
        sockaddr = info[4]
        try:
            ip = ipaddress.ip_address(sockaddr[0])
        except ValueError:
            return False, "Некорректный адрес"
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return False, "Внутренние адреса запрещены"
    return True, ""


@app.get("/api/radio/stream")
async def radio_stream(request: Request, url: str = Query(..., max_length=600),
                       user: Optional[User] = Depends(get_current_user)):
    ok, err = check_rate_limit("/api/radio/stream", request)
    if not ok:
        raise HTTPException(429, detail=err)
    # Кураторские станции — всем; произвольный URL — только авторизованным,
    # иначе endpoint превращается в анонимный streaming-прокси.
    host = (urlparse(url).hostname or "").lower()
    if host not in _RADIO_ALLOWED_HOSTS and user is None:
        raise HTTPException(401, "Свой URL потока доступен после входа в аккаунт")
    valid, why = await _validate_stream_url(url)
    if not valid:
        raise HTTPException(400, detail=why)

    timeout = httpx.Timeout(connect=10.0, read=30.0, write=10.0, pool=10.0)
    # Редиректам не следуем автоматически: каждый hop перепроверяем на SSRF —
    # публичный хост мог бы одним 302 увести прокси на внутренний адрес.
    client = httpx.AsyncClient(timeout=timeout, follow_redirects=False)
    headers = {"User-Agent": "Mozilla/5.0 (Erudit radio proxy)", "Icy-MetaData": "0"}
    try:
        resp = None
        current_url = url
        for _hop in range(4):
            req = client.build_request("GET", current_url, headers=headers)
            resp = await client.send(req, stream=True)
            if resp.status_code not in (301, 302, 303, 307, 308):
                break
            location = resp.headers.get("location", "")
            await resp.aclose()
            resp = None
            if not location:
                raise HTTPException(502, detail="Битый редирект потока")
            current_url = str(httpx.URL(current_url).join(location))
            valid, why = await _validate_stream_url(current_url)
            if not valid:
                raise HTTPException(400, detail=f"Редирект отклонён: {why}")
        if resp is None:
            raise HTTPException(502, detail="Слишком много редиректов")
    except HTTPException:
        await client.aclose()
        raise
    except Exception:
        await client.aclose()
        raise HTTPException(502, detail="Поток недоступен")
    if resp.status_code >= 400:
        await resp.aclose()
        await client.aclose()
        raise HTTPException(502, detail=f"Поток вернул {resp.status_code}")

    media_type = resp.headers.get("content-type", "audio/mpeg").split(";")[0].strip() or "audio/mpeg"

    async def body():
        try:
            async for chunk in resp.aiter_bytes(16384):
                yield chunk
        except Exception:
            pass
        finally:
            await resp.aclose()
            await client.aclose()

    return StreamingResponse(
        body(),
        media_type=media_type,
        headers={
            "Cache-Control": "no-cache, no-store",
            "Access-Control-Allow-Origin": "*",
            # Аудио уже сжато — отключаем gzip-middleware для этого ответа.
            "Content-Encoding": "identity",
        },
    )


# --- API: профили и статистика ---

@app.get("/api/users/{username}")
async def get_profile(username: str, request: Request, session: AsyncSession = Depends(get_session)):
    ok, err = check_rate_limit("/api/users", request)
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

    # --- Био ---
    if "bio" in payload:
        user.bio = (payload.get("bio") or "")[:500]

    # --- Аватар (URL картинки) ---
    if "avatar_url" in payload:
        avatar = (payload.get("avatar_url") or "").strip()
        if avatar:
            # Строгая валидация: только http/https с хостом, без управляющих
            # символов и пробелов (защита от javascript:/data: и XSS, см. C2/C3).
            if len(avatar) > 512 or any(c in avatar for c in "\r\n\t <>\"'"):
                raise HTTPException(400, "Некорректная ссылка на аватар")
            parsed = urlparse(avatar)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise HTTPException(400, "Некорректная ссылка на аватар")
            user.avatar_url = avatar
        else:
            user.avatar_url = None

    # --- Смена пароля (только для локальных аккаунтов) ---
    new_password = (payload.get("new_password") or "").strip()
    if new_password:
        if user.provider != "local":
            raise HTTPException(400, "Пароль можно менять только у локального аккаунта")
        if len(new_password) < 6:
            raise HTTPException(400, "Пароль должен быть не короче 6 символов")
        current_password = payload.get("current_password") or ""
        if not user.password_hash or not verify_password(current_password, user.password_hash):
            raise HTTPException(400, "Неверный текущий пароль")
        user.password_hash = hash_password(new_password)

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


# Ходы, обмен и пас идут ИСКЛЮЧИТЕЛЬНО через WebSocket, где player_id жёстко
# привязан к авторизованному сокету. HTTP-эндпоинты для exchange/pass были
# удалены: они принимали player_id из URL без проверки авторизации, позволяя
# кому угодно пасовать/менять буквы за чужого игрока (см. аудит C1).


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


def _validate_placements(placements):
    """Проверить форму payload до передачи в игровую логику (см. аудит H3/I1).

    Бросает MoveError при некорректной структуре — она ловится в WS-цикле и
    отправляется клиенту как обычная игровая ошибка, без утечки трейсбека.
    """
    if not isinstance(placements, list) or not (1 <= len(placements) <= 15):
        raise MoveError("Некорректный ход")
    for p in placements:
        if not isinstance(p, dict):
            raise MoveError("Некорректный ход")
        row, col, letter = p.get("row"), p.get("col"), p.get("letter")
        if not isinstance(row, int) or not isinstance(col, int):
            raise MoveError("Некорректные координаты")
        if not (0 <= row <= 14 and 0 <= col <= 14):
            raise MoveError("Координаты вне доски")
        if not isinstance(letter, str) or not (1 <= len(letter) <= 2):
            raise MoveError("Некорректная буква")


def _validate_letters(letters):
    if not isinstance(letters, list) or len(letters) > 7:
        raise MoveError("Некорректный список букв")
    for l in letters:
        if not isinstance(l, str) or not (1 <= len(l) <= 2):
            raise MoveError("Некорректная буква")


async def persist_finished_game(room):
    """Сохранить завершённую игру в БД. Идемпотентно: вызывается и в момент
    финиша (WS/таймер/бот), и из cleanup_old для той же комнаты — без флага
    статистика и ELO начислялись бы дважды. При ошибке БД флаг снимается,
    чтобы cleanup_old повторил попытку."""
    if getattr(room, "_persisted", False):
        return
    room._persisted = True  # ставим до await — конкурентный вызов увидит флаг
    try:
        await _persist_finished_game_inner(room)
    except Exception:
        room._persisted = False
        raise


async def _persist_finished_game_inner(room):
    from datetime import datetime, timezone
    async with async_session_maker() as sess:
        g = Game(
            room_name=room.name,
            max_score=room.max_score,
            turn_seconds=room.turn_seconds,
            started_at=datetime.fromtimestamp(room.created_at, tz=timezone.utc).replace(tzinfo=None),
            finished_at=db_utcnow(),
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
    from datetime import datetime, timezone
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
                        created_at=datetime.fromtimestamp(room.created_at, tz=timezone.utc).replace(tzinfo=None),
                        started_at=datetime.fromtimestamp(room.created_at, tz=timezone.utc).replace(tzinfo=None) if room.started else None,
                    )
                    sess.add(room_db)
                else:
                    room_db.name = room.name
                    room_db.max_score = room.max_score
                    room_db.owner_id = room.owner_id
                    room_db.created_at = datetime.fromtimestamp(room.created_at, tz=timezone.utc).replace(tzinfo=None)
                    if room.started and not room_db.started_at:
                        room_db.started_at = datetime.fromtimestamp(room.created_at, tz=timezone.utc).replace(tzinfo=None)
        await sess.commit()


_CLEANUP_INTERVAL = 300        # как часто чистим (сек)
_ROOM_TTL = 3600               # пустую/мёртвую комнату удаляем через час


async def cleanup_old():
    """Периодическая фоновая очистка: завершённые/протухшие комнаты, пустые
    bucket'ы rate-limiter'а. Раньше выполнялась один раз при старте и больше
    никогда — память росла без ограничений (см. аудит D1)."""
    while True:
        try:
            await asyncio.sleep(_CLEANUP_INTERVAL)
            now = time.time()
            for rid, room in list(manager.rooms.items()):
                has_conns = bool(connections.get(rid))
                if room.finished:
                    await persist_finished_game(room)
                    manager.delete_room(rid)
                    connections.pop(rid, None)
                    locks.pop(rid, None)
                elif not has_conns and (now - getattr(room, "created_at", now)) > _ROOM_TTL:
                    # Пустая комната, в которой давно никого нет.
                    manager.delete_room(rid)
                    connections.pop(rid, None)
                    locks.pop(rid, None)

            # Удаляем пустые/устаревшие ключи rate-limiter'а.
            window_start = now - _RATE_LIMIT_WINDOW
            for key in list(_rate_limiter.keys()):
                fresh = [ts for ts in _rate_limiter[key] if ts > window_start]
                if fresh:
                    _rate_limiter[key] = fresh
                else:
                    del _rate_limiter[key]

            # Чистим таблицу rooms: состояние комнат живёт в памяти и при
            # рестарте не восстанавливается, поэтому строки, которых уже нет
            # в manager.rooms, — мёртвые и копились бы бесконечно.
            from sqlalchemy import delete as _sql_delete
            alive_ids = list(manager.rooms.keys())
            async with async_session_maker() as sess:
                await sess.execute(_sql_delete(Room).where(Room.id.not_in(alive_ids)))
                await sess.commit()
        except asyncio.CancelledError:
            raise
        except Exception:
            traceback.print_exc()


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
                    min_word_len=2 if room.allow_two_letter_words else 3,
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


COUNTDOWN_SECONDS = 5


def maybe_update_countdown(room_id: str):
    """Лобби-автостарт. Если все люди готовы — запустить обратный отсчёт.
    Если кто-то снял готовность/вышел — отсчёт отменяется.
    Возвращает True, если состояние отсчёта изменилось (нужен broadcast)."""
    room = manager.get_room(room_id)
    if not room or room.started or room.finished:
        return False
    if room.all_humans_ready():
        if room.countdown_deadline is None:
            room.countdown_deadline = time.time() + COUNTDOWN_SECONDS
            return True
        return False
    else:
        if room.countdown_deadline is not None:
            room.countdown_deadline = None
            return True
        return False


async def timer_loop():
    """Каждую секунду: проверяем истёкшие таймеры, авто-пас, лобби-отсчёт."""
    while True:
        await asyncio.sleep(1)
        # Периодически сохраняем активные комнаты (каждые 30 секунд)
        if random.randint(0, 30) == 0:
            await persist_active_rooms()
        to_broadcast = []
        # --- Лобби: обратный отсчёт до автостарта ---
        for rid, room in list(manager.rooms.items()):
            if room.started or room.finished:
                continue
            if room.countdown_deadline is None:
                continue
            if time.time() >= room.countdown_deadline:
                async with _lock_for(rid):
                    if (not room.started and not room.finished
                            and room.all_humans_ready()):
                        try:
                            room.start()
                        except ValueError:
                            room.countdown_deadline = None
                    else:
                        room.countdown_deadline = None
                to_broadcast.append(rid)
        for rid in to_broadcast:
            await broadcast(rid)
            maybe_schedule_bot_turn(rid)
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
    # Анти-CSWSH: браузер всегда шлёт Origin на WS-хендшейк. Кука сессии
    # уходит вместе с ним, поэтому чужие сайты отклоняем до accept().
    ws_origin = ws.headers.get("origin")
    if ws_origin:
        origin_host = urlparse(ws_origin).netloc.lower()
        allowed = _ALLOWED_ORIGIN_HOSTS | {ws.headers.get("host", "").lower()}
        if origin_host not in allowed:
            log.warning("CSWSH: отклонён WS-хендшейк с Origin=%s", ws_origin)
            await ws.close(code=4403)
            return
    await ws.accept()
    room = manager.get_room(room_id)
    if not room:
        await send_error(ws, "Комната не найдена")
        await ws.close()
        return

    # Достаём юзера по куке. Гостевой режим убран — играть может только
    # авторизованный пользователь.
    session_cookie = ws.cookies.get(COOKIE_NAME)
    auth_user = await get_or_create_user_for_ws(session_cookie or "")
    if not auth_user:
        await send_error(ws, "Войдите в аккаунт, чтобы играть")
        await ws.close()
        return

    player_id: str = ""
    player_name: str = ""

    try:
        raw = await ws.receive_text()
        msg = json.loads(raw)
        if msg.get("type") != "join":
            await send_error(ws, "Ожидалось сообщение join")
            await ws.close()
            return

        # Имя берём из аккаунта (гостей больше нет).
        player_name = auth_user.username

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
                       user_id=auth_user.id,
                       avatar_url=auth_user.avatar_url)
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
        # Новый игрок в лобби не готов — отменить запущенный отсчёт, если был
        maybe_update_countdown(room_id)
        await broadcast(room_id)
        # На случай возобновления: если ход сейчас у бота — продолжим игру за него
        maybe_schedule_bot_turn(room_id)

        # Анти-флуд на сокет: не более _WS_MAX_MSGS сообщений за _WS_WINDOW сек
        # (см. аудит H5). Превышение — закрываем соединение.
        msg_times: list = []
        while True:
            raw = await ws.receive_text()
            if len(raw) > 16384:
                await send_error(ws, "Сообщение слишком большое")
                continue
            now_ws = time.time()
            msg_times = [ts for ts in msg_times if ts > now_ws - _WS_WINDOW]
            msg_times.append(now_ws)
            if len(msg_times) > _WS_MAX_MSGS:
                await send_error(ws, "Слишком много сообщений")
                await ws.close()
                return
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
                        _validate_placements(placements)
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
                    try:
                        _validate_placements(placements)
                    except MoveError as e:
                        await send_error(ws, str(e))
                        continue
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
                        _validate_letters(letters)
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
                    if not (1 <= len(letter) <= 2):
                        await send_error(ws, "Некорректная буква")
                        continue
                    try:
                        room.blank_swap(player_id, row, col, letter)
                    except MoveError as e:
                        await send_error(ws, str(e))
                        continue
                elif t == "rematch":
                    if not room.finished:
                        await send_error(ws, "Игра ещё не окончена")
                        continue
                    if room.owner_player_id and room.owner_player_id != player_id:
                        await send_error(ws, "Только владелец комнаты может начать новую партию")
                        continue
                    room.reset_for_rematch()
                elif t == "ready":
                    if room.started:
                        await send_error(ws, "Игра уже началась")
                        continue
                    val = bool(msg.get("ready", True))
                    room.set_ready(player_id, val)
                    maybe_update_countdown(room_id)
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
                    maybe_update_countdown(room_id)
                elif t == "remove_bot":
                    if room.owner_player_id and room.owner_player_id != player_id:
                        await send_error(ws, "Только владелец комнаты может удалять ботов")
                        continue
                    bot_pid = (msg.get("bot_id") or msg.get("player_id") or "").strip()
                    if not room.remove_bot(bot_pid):
                        await send_error(ws, "Бот не найден или игра уже идёт")
                        continue
                    maybe_update_countdown(room_id)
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
        # Не раскрываем детали исключения клиенту (см. аудит H3) — логируем на
        # сервере, отправляем обобщённое сообщение.
        traceback.print_exc()
        try:
            await send_error(ws, "Внутренняя ошибка сервера")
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
                    # Игрок ушёл из лобби — пересчитать отсчёт готовности
                    if not room.started:
                        maybe_update_countdown(room_id)
                    try:
                        await broadcast(room_id)
                    except Exception:
                        pass


if __name__ == "__main__":
    import uvicorn
    # ВАЖНО: только 1 воркер — состояние комнат (RoomManager) живёт в памяти
    # процесса. Горизонтальное масштабирование потребует Redis/sticky sessions.
    uvicorn.run(
        "server:app",
        host=os.getenv("HOST", "0.0.0.0"),
        port=int(os.getenv("PORT", "8000")),
        reload=False,
        proxy_headers=True,
        forwarded_allow_ips=os.getenv("FORWARDED_ALLOW_IPS", "127.0.0.1"),
    )
